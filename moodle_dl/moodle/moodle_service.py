import asyncio
import functools
import logging
import re
from collections.abc import AsyncIterator, Collection, Iterable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, replace
from urllib.parse import unquote, urlparse, urlsplit

from moodle_dl.answer_store import AnswerStore
from moodle_dl.blocking_call import wait_for_blocking_call
from moodle_dl.config import ConfigHelper
from moodle_dl.config_reading import describe_unreadable, keys_of_options_of_course
from moodle_dl.database import StateRecorder
from moodle_dl.error_text import describe_error
from moodle_dl.failures import ExpiredLoginError, is_fault_of_one_function
from moodle_dl.file_comparison import take_over_texts_before_a_move
from moodle_dl.file_naming import FileNaming
from moodle_dl.left_out_courses import (
    LeftOutCourse,
    LeftOutCourseStore,
    PublicCourseStore,
    Reason,
    list_of_public_courses_is_unreadable,
    whole_list_is_refused,
)
from moodle_dl.moodle.always_skip import find_always_skipped_files, remove_always_skipped_files
from moodle_dl.moodle.cookie_handler import CookieHandler
from moodle_dl.moodle.core_handler import (
    FIRST_VERSION_WITH_PUBLIC_COURSES,
    CoreHandler,
    NoAccountError,
    is_fault_of_the_server,
    is_refusal_of_moodle,
)
from moodle_dl.moodle.embedded_files import settle_embedded_files
from moodle_dl.moodle.error_answers import NO_ACCESS_TO_THE_COURSE, REFUSED_ACCESS, UNKNOWN_TOKEN
from moodle_dl.moodle.former_addresses import FormerAddresses
from moodle_dl.moodle.mods import (
    ALL_MODS,
    belongs_to_a_switched_off_option,
    fetch_mods_files,
    get_all_mods,
    get_mod_plurals,
    log_extent_of_full_sync,
)
from moodle_dl.moodle.pending_files import add_pending_files, note_files_listed_only_once
from moodle_dl.moodle.places_of_saved_posts import use_places_of_saved_posts
from moodle_dl.moodle.public_courses import PublicCourses, fetch_public_courses
from moodle_dl.moodle.remembered_answers import RememberedAnswers
from moodle_dl.moodle.request_helper import (
    BadStatusError,
    NoWebServiceError,
    RequestHelper,
    RequestRejectedError,
)
from moodle_dl.moodle.result_builder import ResultBuilder
from moodle_dl.moodle.same_named_events import separate_same_named_events
from moodle_dl.moodle.saved_error_answers import add_files_with_saved_error
from moodle_dl.moodle.saved_posts import SavedPosts
from moodle_dl.moodle.texts_in_flat_courses import follow_sections_of_texts_in_flat_courses
from moodle_dl.moodle.view_logging import (
    log_activities_without_file,
    remove_files_that_would_log_a_view,
)
from moodle_dl.moved_database import load_former_addresses
from moodle_dl.names_of_activities import follow_new_name
from moodle_dl.types import (
    SECTION_ID_OFF_COURSE_PAGE,
    Course,
    File,
    MoodleDlOpts,
    MoodleURL,
    UnreadPart,
    is_off_course_page_excluded,
)
from moodle_dl.utils import determine_ext

# A label can have letters of any script, but no space and no ASCII sign except hyphen and underscore.
_LABEL = r'[^\s\x00-,./:-@\[-^`{-\x7f]+'
_HOST_NAME = re.compile(rf'{_LABEL}(\.{_LABEL})*\.?')
# Moodle creates tokens with 32 letters and digits.
_MIN_TOKEN_LENGTH = 32


def _in_the_order_of_moodle(changes: list[Course], courses: list[Course]) -> list[Course]:
    "Courses that Moodle no longer names come last."
    places = {course.id: place for place, course in enumerate(courses)}
    return sorted(changes, key=lambda course: places.get(course.id, len(places)))


def _describe_failed_course(course_id: int, error: Exception, is_own: bool = False, name: str = '') -> LeftOutCourse:
    if is_fault_of_the_server(error):
        reason = Reason.SERVER_FAILS
    elif getattr(error, 'error_code', '') == NO_ACCESS_TO_THE_COURSE and not is_own:
        reason = Reason.NO_ACCESS
    else:
        reason = Reason.NO_CONTENT
    return LeftOutCourse(course_id, reason, is_own, name, describe_error(error))


async def _let_a_stop_take_effect() -> None:
    "Between two steps that block. A task ends only while it waits."
    await asyncio.sleep(0)


@dataclass(frozen=True)
class ScannedCourses:
    # Those of the user, also the ones that he left out. Without public courses.
    listed_ids: tuple[int, ...] = ()
    # With public courses, also those that Moodle did not give
    chosen_ids: tuple[int, ...] = ()
    # The chosen ones in which the user is not enrolled, also those that Moodle did not give
    public_ids: tuple[int, ...] = ()
    # Those of the user first. The whole list of public courses can be one of them.
    left_out: tuple[LeftOutCourse, ...] = ()
    # Chosen ones that did not arrive because of a fault of the server. It can pass by itself, so no channel tells it.
    missed: tuple[LeftOutCourse, ...] = ()

    @property
    def are_all_left_out(self) -> bool:
        return bool(self.listed_ids) and not self.chosen_ids

    @property
    def have_all_unreadable_options(self) -> bool:
        "Whether no course was scanned for this reason"
        unreadable = {course.course_id for course in self.left_out if course.reason is Reason.UNREADABLE_OPTIONS}
        return bool(unreadable) and unreadable >= {*self.chosen_ids}

    @property
    def ids_without_an_answer(self) -> tuple[int, ...]:
        "Of which this scan could not find out anything"
        is_list_refused = any(course.reason is Reason.LIST_REFUSED for course in self.left_out)
        return (*(course.course_id for course in self.missed), *(self.public_ids if is_list_refused else ()))

    def with_more_left_out(self, courses: Iterable[LeftOutCourse]) -> 'ScannedCourses':
        return replace(self, left_out=tuple(sorted((*courses, *self.left_out), key=lambda course: not course.is_own)))


class MoodleService:
    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts):
        self.config = config
        self.opts = opts
        # Of the last fetch_state()
        self.scanned_courses = ScannedCourses()

    def obtain_login_token(self, username: str, password: str, moodle_url: MoodleURL) -> tuple[str, str | None]:
        "@return: The token, and the private token if the site gives one"
        login_data = {'username': username, 'password': password, 'service': 'moodle_mobile_app'}
        response = RequestHelper(self.config, self.opts, moodle_url, None).get_login(login_data)

        fields = response if isinstance(response, dict) else {}
        token, private_token = fields.get('token'), fields.get('privatetoken')
        if not isinstance(token, str) or not token:
            # = we didn't get an error page (checked by the RequestHelper) but
            # somehow we don't have the needed token
            raise RuntimeError('Invalid response received from the Moodle System!  No token was received.')

        return token, private_token if isinstance(private_token, str) else None

    def get_courses_list(
        self, core_handler: CoreHandler, user_id: int, naming: FileNaming, ids_to_ask_alone: Collection[int] = ()
    ) -> list[Course]:
        """
        Also fills scanned_courses.
        @param ids_to_ask_alone: See fetch_public_courses()
        @raise Exception: Also a fault of the server if it hits every chosen course
        """
        download_public_course_ids = self.config.get_download_public_course_ids()
        download_course_ids = self.config.get_download_course_ids() + download_public_course_ids
        dont_download_course_ids = self.config.get_dont_download_course_ids()
        course_filter_mode = self.config.get_course_filter_mode()

        def is_wanted(course_id: int) -> bool:
            return MoodleService.should_download_course(
                course_id, download_course_ids, dont_download_course_ids, course_filter_mode
            )

        listed_courses = {course.id: course for course in core_handler.fetch_courses(user_id, naming)}
        chosen_courses = [course for course in listed_courses.values() if is_wanted(course.id)]
        public_ids = tuple(
            course_id
            for course_id in dict.fromkeys(download_public_course_ids)
            if course_id not in listed_courses and is_wanted(course_id)
        )
        unreadable = self._find_courses_with_unreadable_options(chosen_courses, public_ids)
        unreadable_ids = {course.course_id for course in unreadable}
        own_courses = [course for course in chosen_courses if course.id not in unreadable_ids]
        public_courses, left_out = self._fetch_public_courses(
            core_handler,
            [course_id for course_id in public_ids if course_id not in unreadable_ids],
            naming,
            ids_to_ask_alone,
        )
        if not self.config.is_choice_of_public_courses_readable():
            unreadable.append(list_of_public_courses_is_unreadable())
        faults = public_courses.faults
        if faults and not own_courses and not public_courses.shown:
            raise next(iter(faults.values()))

        self.scanned_courses = ScannedCourses(
            listed_ids=tuple(listed_courses),
            chosen_ids=(*(course.id for course in chosen_courses), *public_ids),
            public_ids=public_ids,
            left_out=left_out,
            missed=tuple(_describe_failed_course(course_id, error) for course_id, error in faults.items()),
        ).with_more_left_out(unreadable)
        return own_courses + public_courses.shown

    def _find_courses_with_unreadable_options(
        self, own_courses: list[Course], public_ids: Collection[int]
    ) -> list[LeftOutCourse]:
        names = {course.id: course.fullname for course in own_courses}
        return [
            LeftOutCourse(
                course_id,
                Reason.UNREADABLE_OPTIONS,
                is_own=course_id in names,
                name=names.get(course_id, ''),
                technical_text=describe_unreadable(wrong_values),
                unreadable_options=keys_of_options_of_course(wrong_values),
            )
            for course_id in (*names, *public_ids)
            if (wrong_values := self.config.find_unreadable_options_of_course(course_id))
        ]

    def _fetch_public_courses(
        self,
        core_handler: CoreHandler,
        course_ids: Collection[int],
        naming: FileNaming,
        ids_to_ask_alone: Collection[int],
    ) -> tuple[PublicCourses, tuple[LeftOutCourse, ...]]:
        "@return: Also the courses that Moodle refuses or does not show"
        if course_ids and core_handler.version < FIRST_VERSION_WITH_PUBLIC_COURSES:
            return PublicCourses(), (whole_list_is_refused('Public courses need Moodle 3.2 or later.'),)
        try:
            with self.recognising_expired_login():
                courses = fetch_public_courses(core_handler, course_ids, naming, ids_to_ask_alone)
        except Exception as error:
            if not is_refusal_of_moodle(error):
                raise
            return PublicCourses(), (whole_list_is_refused(describe_error(error)),)
        known_ids = {*(course.id for course in courses.shown), *courses.faults}
        return courses, tuple(
            _describe_failed_course(course_id, courses.refusals[course_id])
            if course_id in courses.refusals
            else LeftOutCourse(course_id, Reason.NOT_SHOWN)
            for course_id in course_ids
            if course_id not in known_ids
        )

    def _leave_out_failed_courses(self, courses: list[Course], errors: dict[int, Exception]) -> list[Course]:
        """
        @param errors: What came instead of the content, by course id
        @raise Exception: No course has arrived, and the server has a fault or the user is enrolled in one of them.
            Then this is no fault of single courses.
        """
        own_ids = set(self.scanned_courses.listed_ids)
        failed = [
            _describe_failed_course(course.id, errors[course.id], course.id in own_ids, course.fullname)
            for course in courses
            if course.id in errors
        ]
        if len(failed) == len(courses):
            for course in sorted(failed, key=lambda course: course.reason is not Reason.SERVER_FAILS):
                if course.is_own or course.reason is Reason.SERVER_FAILS:
                    raise errors[course.course_id]
        scanned = self.scanned_courses
        missed = [course for course in failed if course.reason is Reason.SERVER_FAILS]
        self.scanned_courses = replace(
            scanned.with_more_left_out(course for course in failed if course.reason is not Reason.SERVER_FAILS),
            missed=(*missed, *scanned.missed),
        )
        return [course for course in courses if course.id not in errors]

    def _name_left_out_courses(self, database: StateRecorder) -> None:
        def add_names(courses: tuple) -> tuple:
            return tuple(
                replace(course, name=course.name.strip() or self._find_saved_name(course.course_id, database))
                for course in courses
            )

        scanned = self.scanned_courses
        self.scanned_courses = replace(scanned, left_out=add_names(scanned.left_out), missed=add_names(scanned.missed))

    def _find_saved_name(self, course_id: int, database: StateRecorder) -> str:
        "@return: Empty if there is none"
        return self.config.get_saved_name_of_course(course_id) or database.get_name_of_course(course_id)

    def connect(self) -> tuple[CoreHandler, int]:
        """
        @return: The client of the saved login, which knows the version of the Moodle, and the id of the user
        @raise ValueError: Nobody is logged in
        """
        core_handler = CoreHandler(RequestHelper(self.config, self.opts, *self.config.get_login()))
        user_id, _ = self.get_user_id_and_version(core_handler)
        return core_handler, user_id

    def get_user_id_and_version(self, core_handler: CoreHandler) -> tuple[int, int]:
        """
        Asks the Moodle, because its version changes. The ones in config.json help if only this function of the Moodle
        fails.
        """
        try:
            user_id, version = core_handler.fetch_userid_and_version()
            logging.debug('Detected moodle version: %d', version)
        except (RequestRejectedError, NoWebServiceError, BadStatusError, NoAccountError) as error:
            user_id, version = self.config.get_userid_and_version_of(core_handler.client.token)
            if user_id is None or not self._can_saved_account_help(error):
                raise
            logging.warning(
                'The Moodle does not tell its version, so the user id and the version in config.json are used: %s',
                describe_error(error),
            )
            core_handler.version = version
        return user_id, version

    @contextmanager
    def recognising_expired_login(self) -> Iterator[None]:
        """
        Around requests to the Moodle.
        @raise ExpiredLoginError: Instead of the refusal, if the saved login is the reason
        """
        try:
            yield
        except RequestRejectedError as error:
            if error.error_code in (UNKNOWN_TOKEN, REFUSED_ACCESS):
                self.check_that_login_is_valid()
            raise

    @asynccontextmanager
    async def recognising_expired_login_in_a_scan(self) -> AsyncIterator[None]:
        "Like recognising_expired_login(), and a stop does not wait for the answer of the Moodle."
        try:
            yield
        except RequestRejectedError as error:
            if error.error_code in (UNKNOWN_TOKEN, REFUSED_ACCESS):
                await wait_for_blocking_call(self.check_that_login_is_valid)
            raise

    def check_that_login_is_valid(self) -> None:
        """
        Asks the Moodle after it refused something. It deletes an expired token with the first refusal, so it does not
        know it now. If it only refuses again, somebody has closed a function or the access of apps.
        @raise ExpiredLoginError: The user has to log in again.
        """
        # Each client with this option starts responses.log anew, and the one of the run writes to it.
        opts = replace(self.opts, log_responses=False)
        client = RequestHelper(self.config, opts, *self.config.get_login())
        try:
            CoreHandler(client).fetch_account()
        except (RequestRejectedError, NoWebServiceError, BadStatusError, NoAccountError) as error:
            if isinstance(error, RequestRejectedError) and error.error_code == UNKNOWN_TOKEN:
                raise ExpiredLoginError from None
            if not self._can_saved_account_help(error):
                raise

    @staticmethod
    def _can_saved_account_help(error: Exception) -> bool:
        # An expired token can look like a fault of one function here. Then the next request ends the run.
        return isinstance(error, NoAccountError) or is_fault_of_one_function(error)

    async def fetch_state(
        self,
        database: StateRecorder,
        keep_always_skipped: bool = False,
        connection: tuple[CoreHandler, int] | None = None,
    ) -> list[Course]:
        """
        Fetch the current status of the configured Moodle account and compare it with the last known state
        It does not download the files. The known state changes only for activities that a teacher hid and shows
        again, and for notes: of files that turn out to be saved, of missing events, see same_named_events.py, of always
        skipped files, see pending_files.py, and of public courses, see PublicCourseStore.
        @param keep_always_skipped: Also return the files in always_skip_files, for a preview that can restore them
        @param connection: What connect() has returned, if it was already called
        @return: List with detected changes between the new and old state
        """
        logging.debug('Fetching current Moodle state...')
        naming = self.config.get_file_naming()
        core_handler, user_id = connection or self.connect()
        version = core_handler.version
        request_helper = core_handler.client
        # Another program can have logged in meanwhile, and a save in the window takes its login over.
        privatetoken = self.config.get_private_token_of(request_helper.token)
        moodle_url = request_helper.moodle_url

        view_logging_mods = self.config.get_view_logging_mods()
        are_cookies_valid = False
        if self.config.get_download_also_with_cookie() or view_logging_mods:
            cookie_handler = CookieHandler(request_helper, version, self.config, self.opts)
            are_cookies_valid = cookie_handler.check_and_fetch_cookies(privatetoken, user_id)
            if not are_cookies_valid:
                logging.warning(
                    'No valid Moodle cookie, so files that need one are skipped in this run. Either the private token'
                    ' is missing (get one with `moodle-dl --new-token`), or Moodle refused a new cookie. It allows only'
                    ' one every 6 minutes.'
                )

        left_out_courses = LeftOutCourseStore(database.db_file)
        ids_to_ask_alone = left_out_courses.load_ids_to_ask_alone()
        courses = await wait_for_blocking_call(
            lambda: self.get_courses_list(core_handler, user_id, naming, ids_to_ask_alone)
        )
        removed_public_ids = PublicCourseStore(database.db_file).update(
            self.scanned_courses.public_ids, self.scanned_courses.listed_ids
        )

        former_addresses = FormerAddresses(moodle_url, load_former_addresses(database.db_file))
        async with request_helper.connections:
            core_contents, errors = await core_handler.async_load_core_contents(
                courses, ids_missed_last_time=left_out_courses.load_ids_with_a_fault()
            )
            if any(getattr(error, 'error_code', '') == REFUSED_ACCESS for error in errors.values()):
                await wait_for_blocking_call(self.check_that_login_is_valid)
            courses = self._leave_out_failed_courses(courses, errors)
            remembered_answers = RememberedAnswers(
                request_helper, version, AnswerStore(database.db_file, moodle_url.url_base, user_id)
            )
            mods = get_all_mods(
                request_helper,
                version,
                user_id,
                database.get_last_timestamp_per_mod_module(),
                self.config,
                remembered_answers,
                SavedPosts(
                    database.get_all_saved_texts_of_forums(), [pending.file for pending in database.get_pending_files()]
                ),
                naming,
                former_addresses,
                self.opts.full_sync,
            )
            if self.opts.full_sync:
                log_extent_of_full_sync(mods)
            async with remembered_answers.finishing_sent_requests():
                fetched_mods_files = await fetch_mods_files(mods, courses, core_contents)
            if request_helper.has_doubt_about_token:
                # Otherwise the files behind the refused calls would count as deleted.
                await wait_for_blocking_call(self.check_that_login_is_valid)
            await remembered_answers.finish_sync()

        await _let_a_stop_take_effect()
        logging.debug('Combine API results...')
        ResultBuilder(moodle_url, version, get_mod_plurals(), former_addresses).add_files_to_courses(
            courses, core_contents, fetched_mods_files
        )

        await _let_a_stop_take_effect()
        logging.debug('Checking for changes...')
        if former_addresses:
            stored_files = {course.id: course.files for course in database.get_stored_files()}
            for course in courses:
                take_over_texts_before_a_move(stored_files.get(course.id, []), course.files)
        use_places_of_saved_posts(courses, database, self.opts.full_sync)
        follow_sections_of_texts_in_flat_courses(self.add_options_to_courses(courses), database)
        separate_same_named_events(courses, database)
        database.restore_reappeared_activities(
            {file.module_id for course in courses for file in course.files if file.view_logging_mod is not None}
        )
        self._keep_files_of_renamed_activities(courses)
        changes = database.changes_of_new_version(courses)
        if not self.opts.without_downloading_files:
            changes = add_files_with_saved_error(changes, courses, database, moodle_url)
        changes = add_pending_files(changes, courses, database, self.config, moodle_url)
        changes = self.add_options_to_courses(changes)
        scanned = self.scanned_courses
        reported_ids = {course.course_id for course in scanned.left_out} | set(scanned.ids_without_an_answer)
        changes = self.filter_courses(
            changes, self.config, are_cookies_valid, courses, reported_ids | removed_public_ids
        )
        changes = remove_files_that_would_log_a_view(
            changes, moodle_url, view_logging_mods, are_cookies_valid, database
        )
        if view_logging_mods:
            log_activities_without_file(database, {course.id for course in courses}, view_logging_mods)
        always_skip_files = self.config.get_always_skip_files()
        changes = settle_embedded_files(changes, database, moodle_url, always_skip_files)
        # The user can stop skipping them at any time.
        note_files_listed_only_once(
            ((course.id, file) for course in changes for file in find_always_skipped_files(course, always_skip_files)),
            database,
        )
        if not keep_always_skipped:
            changes = remove_always_skipped_files(changes, always_skip_files)

        self._name_left_out_courses(database)
        return _in_the_order_of_moodle(changes, courses)

    def _keep_files_of_renamed_activities(self, courses: list[Course]) -> None:
        "What an option has switched off is not listed. It moves too, so that the files of an activity stay together."
        for course in courses:
            is_left_behind = functools.partial(self._is_switched_off_and_renamed, course)
            course.unread_parts.append(UnreadPart(module_modname='', module_id=None, contains=is_left_behind))

    def _is_switched_off_and_renamed(self, course: Course, entry: File) -> bool:
        return follow_new_name(course, entry) is not None and belongs_to_a_switched_off_option(
            self.config, course.id, entry
        )

    def add_options_to_courses(self, courses: list[Course]):
        "Updates the courses with their options"
        for course in courses:
            course.overwrite_name_with = self.config.get_own_name_of_course(course.id)
            course.create_directory_structure = self.config.get_option_of_course(
                course.id, 'create_directory_structure'
            )
            course.excluded_sections = self.config.get_excluded_sections(course.id)

        return courses

    @staticmethod
    def filter_courses(
        changes: list[Course],
        config: ConfigHelper,
        are_cookies_valid: bool = True,
        courses_list: list[Course] = None,
        reported_ids: Collection[int] = (),
    ) -> list[Course]:
        """
        Filters the changes course list from courses that
        should not get downloaded
        @param config: ConfigHelper to obtain all the different filter configs
        @param are_cookies_valid: Whether links that need a Moodle cookie can be downloaded
        @param courses_list: A list of all courses that are available online
        @param reported_ids: Courses that are not in courses_list, and the user knows it or hears of it in another way
        @return: filtered changes course list
        """

        download_course_ids = config.get_download_course_ids()
        dont_download_course_ids = config.get_dont_download_course_ids()
        download_public_course_ids = config.get_download_public_course_ids()
        download_descriptions = config.get_download_descriptions()
        download_links_in_descriptions = config.get_download_links_in_descriptions()
        exclude_file_extensions = config.get_exclude_file_extensions()
        max_file_size = config.get_max_file_size()
        course_filter_mode = config.get_course_filter_mode()
        always_skip_files = config.get_always_skip_files()

        download_also_with_cookie = config.get_download_also_with_cookie() and are_cookies_valid

        filtered_changes = []

        for course in changes:
            if not MoodleService.should_download_course(
                course.id,
                download_course_ids + download_public_course_ids,
                dont_download_course_ids,
                course_filter_mode,
            ):
                # Filter courses that should not be downloaded
                continue

            if courses_list is not None:
                not_online = True
                # Filter courses that are not available online
                for online_course in courses_list:
                    if online_course.id == course.id:
                        not_online = False
                        break
                if not_online:
                    if course.id not in reported_ids:
                        logging.warning(
                            'The course with id %d is not in the list of courses of this run. Its files stay as they'
                            ' are.',
                            course.id,
                        )
                    continue

            course_files = []
            for file in course.files:
                if not MoodleService.should_download_section(file.section_id, course.excluded_sections):
                    continue
                if file.is_move_to_new_name:
                    # Nothing is downloaded, and no option splits the folder of an activity.
                    course_files.append(file)
                    continue

                # Filter files based on module options
                modules_conditions_met = True
                for mod in ALL_MODS:
                    if not (file.is_saved_again or mod.download_condition(config, file)):
                        modules_conditions_met = False
                        break

                # Filter Files based on other options
                if (
                    modules_conditions_met
                    # Filter Description Files (except the forum posts)
                    and (download_descriptions or not file.is_optional_description)
                    # Filter embedded files like the text they belong to
                    and (download_descriptions or download_links_in_descriptions or not file.has_optional_text)
                    # Filter Files that requiere a Cookie
                    and (
                        download_also_with_cookie
                        or not file.module_modname.startswith('cookie_mod-')
                        # remove_files_that_would_log_a_view() decides about these
                        or file.view_logging_mod is not None
                    )
                    # Exclude files whose file extension is blacklisted
                    and (determine_ext(file.content_filename).lower() not in exclude_file_extensions)
                    # Exclude files that are bigger than max_file_size
                    and (max_file_size == 0 or file.content_filesize < max_file_size)
                ):
                    course_files.append(file)
            course.files = course_files

            # Filter Description URLs
            always_skipped_ids = {id(file) for file in find_always_skipped_files(course, always_skip_files)}
            course_files = []
            for file in course.files:
                if not file.content_type == 'description-url':
                    course_files.append(file)

                elif file.is_move_to_new_name:
                    course_files.append(file)

                elif download_links_in_descriptions:
                    add_description_url = True
                    for test_file in course.files:
                        if file.content_fileurl == test_file.content_fileurl:
                            if test_file.content_type != 'description-url':
                                # If a URL in a description also exists as a real link in the course,
                                # then ignore this URL
                                add_description_url = False
                                break
                            if file.module_id > test_file.module_id and id(test_file) not in always_skipped_ids:
                                # Always use the link from the older description.
                                add_description_url = False
                                break

                    if add_description_url:
                        course_files.append(file)
            course.files = course_files

            if len(course.files) > 0:
                filtered_changes.append(course)

        return filtered_changes

    @staticmethod
    def should_download_course(
        course_id: int, download_course_ids: list[int], dont_download_course_ids: list[int], course_filter_mode: str
    ) -> bool:
        "Return whether a course should be downloaded based on the filter mode"

        if course_filter_mode == "whitelist":
            return course_id in download_course_ids

        return course_id not in dont_download_course_ids

    @staticmethod
    def should_download_section(section_id: int, dont_download_sections_ids: list[int]) -> bool:
        "Checks if a section is not in blacklist"
        if section_id == SECTION_ID_OFF_COURSE_PAGE:
            return not is_off_course_page_excluded(dont_download_sections_ids)
        return section_id not in dont_download_sections_ids or len(dont_download_sections_ids) == 0

    @staticmethod
    def split_moodle_url(moodle_url: str) -> tuple[str, str]:
        """
        Splits a given Moodle URL into the domain and the installation path
        @return: moodle_domain, moodle_path as strings
        """
        moodle_uri = urlparse(moodle_url)
        moodle_domain = moodle_uri.netloc
        moodle_path = moodle_uri.path
        if not moodle_path.endswith('/'):
            moodle_path = moodle_path + '/'

        if moodle_path == '':
            moodle_path = '/'

        return moodle_domain, moodle_path

    @staticmethod
    def parse_moodle_url(address: str) -> MoodleURL:
        """
        @param address: Typed by the user, with http:// or https://
        @return: The address without query. A user name and a password in it stay, because a server can ask for them.
        @raise ValueError: Moodle can not have this address. The message does not repeat it, because it can be the
            answer of a login or a token that was pasted into the wrong field.
        """
        try:
            parts = urlsplit(address.strip())
            host = parts.hostname or ''
            has_valid_port = parts.port != 0
        except ValueError:
            host, has_valid_port = '', False
        is_ip_v6 = ':' in host
        is_like_a_token = host.isalnum() and len(host) >= _MIN_TOKEN_LENGTH
        if (
            not has_valid_port
            or parts.scheme not in ('http', 'https')
            or not (is_ip_v6 or _HOST_NAME.fullmatch(host))
            or is_like_a_token
            or 'token=' in unquote(parts.path)
            # A slash in a password ends the host, and the rest of the password looks like a folder.
            or '@' in parts.path
        ):
            raise ValueError('This is not an address of a Moodle. Copy it from your browser.')
        domain, path = MoodleService.split_moodle_url(address.strip())
        return MoodleURL(use_http=parts.scheme == 'http', domain=domain, path=path)
