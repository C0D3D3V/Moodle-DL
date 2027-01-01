import asyncio
import json
import logging
import math
from collections.abc import Callable, Collection
from dataclasses import dataclass
from http import HTTPStatus
from time import monotonic
from typing import Any

from moodle_dl.failures import is_fault_of_one_function
from moodle_dl.file_naming import FileNaming, clean_section_name
from moodle_dl.http_connections import gather_or_cancel
from moodle_dl.moodle.course_sections import read_sections
from moodle_dl.moodle.request_helper import (
    BadStatusError,
    BusyMoodleError,
    NoWebServiceError,
    RequestHelper,
    RequestRejectedError,
    RetryableRequestError,
)
from moodle_dl.sqlite_transaction import fits_into_database
from moodle_dl.types import Course
from moodle_dl.utils import run_with_final_message

# 3.2
FIRST_VERSION_WITH_PUBLIC_COURSES = 2016120500

# A gateway can need a minute for each fault, and then hundreds of courses would take far too long.
_MOST_SECONDS_WITHOUT_A_COURSE = 300


class DamagedAnswerError(RuntimeError):
    "Moodle did not answer with what was asked for."


class CourseInfo(Course):
    "A course as Moodle describes it to everybody who may see its name"

    def __init__(self, answer: dict, naming: FileNaming):
        super().__init__(answer['id'], str(answer.get('fullname') or ''), naming=naming)
        category = answer.get('categoryname')
        self.category = category if isinstance(category, str) else ''
        # Moodle adds this field only if the user can open the course. An answer of the search never has it.
        self.can_be_opened = 'visible' in answer


class NoAccountError(RuntimeError):
    "The Moodle answers, but does not tell the user id or its version."


@dataclass(frozen=True)
class Account:
    user_id: int
    version_of_the_moodle: int
    # As the Moodle writes it, empty if it does not tell it
    full_name: str = ''


def is_fault_of_the_server(error: Exception | None) -> bool:
    """
    Whether the server failed before Moodle could say anything about what was asked for. It can pass by itself. A 403
    belongs here too: Moodle sends it only if web services are switched off, otherwise a firewall does. A 404 means
    that the script of the web service is not there.
    """
    return isinstance(error, (BadStatusError, NoWebServiceError, BusyMoodleError, RetryableRequestError)) or (
        isinstance(error, RequestRejectedError) and error.error_code == 'dbconnectionfailed'
    )


def wants_fewer_requests(error: Exception) -> bool:
    return isinstance(error, BadStatusError) and error.status == HTTPStatus.TOO_MANY_REQUESTS


def is_refusal_of_moodle(error: Exception) -> bool:
    "Whether Moodle itself does not give what was asked for, and another question can still work."
    return not is_fault_of_the_server(error) and (
        isinstance(error, DamagedAnswerError) or is_fault_of_one_function(error)
    )


def _parse_offered_functions(functions: object) -> frozenset[str] | None:
    if not isinstance(functions, list):
        return None
    names = [function.get('name') for function in functions if isinstance(function, dict)]
    # An empty list is no answer, because each Moodle offers at least the function that gave it.
    return frozenset(name for name in names if isinstance(name, str)) or None


def _has_id(entry: Any) -> bool:
    return isinstance(entry, dict) and type(entry.get('id')) is int and fits_into_database(entry['id'])


def _read_courses(answer: Any, naming: FileNaming) -> list[CourseInfo]:
    """
    @return: Every course that has a usable id
    @raise DamagedAnswerError: The answer is no list
    """
    if not isinstance(answer, list):
        raise DamagedAnswerError('Moodle did not answer with a list of courses.')
    courses = [CourseInfo(course, naming) for course in answer if _has_id(course)]
    if len(courses) < len(answer):
        logging.warning('Moodle lists courses without a usable id. They are left out: %d', len(answer) - len(courses))
    return courses


def _list_in(answer: Any) -> Any:
    return answer.get('courses', []) if isinstance(answer, dict) else None


class CoreHandler:
    """
    Fetches and parses the various endpoints in Moodle.
    """

    def __init__(self, request_helper: RequestHelper):
        self.client = request_helper
        # oldest supported Moodle version
        self.version = 2011120500

    def fetch_userid_and_version(self) -> tuple[int, int]:
        account = self.fetch_account()
        return account.user_id, account.version_of_the_moodle

    def fetch_account(self) -> Account:
        """
        Asks the Moodle who is logged in.
        """
        result = self.client.post('core_webservice_get_site_info')

        userid = result.get('userid') if isinstance(result, dict) else None
        if type(userid) is not int or userid < 1:
            raise NoAccountError('Error could not receive your user ID!')

        version = result.get('version', '2011120500')

        try:
            version = int(version.split('.')[0])
        except Exception as e:
            raise NoAccountError(f'Error could not parse version string: "{version}" Error: {e}') from e

        self.version = version
        self.client.offered_functions = _parse_offered_functions(result.get('functions'))
        full_name = result.get('fullname')
        return Account(userid, version, full_name if isinstance(full_name, str) else '')

    def fetch_courses(self, userid: str, naming: FileNaming) -> list[Course]:
        """
        Queries the Moodle system for all courses the user
        is enrolled in.
        @param userid: the user id
        @return: A list of courses
        """
        data = {'userid': userid}

        return _read_courses(self.client.post('core_enrol_get_users_courses', data), naming)

    def fetch_all_visible_courses(self, naming: FileNaming, log_all_courses_to: str = None) -> list[Course]:
        """
        Queries the Moodle system for all courses available on the system and returns:
        @return: A list of all visible courses
        """
        if self.version < FIRST_VERSION_WITH_PUBLIC_COURSES:
            return []

        result = self.client.post('core_course_get_courses_by_field', timeout=1200)
        if log_all_courses_to is not None:
            with open(log_all_courses_to, 'w', encoding='utf-8') as log_file:
                log_file.write(json.dumps(result, indent=4, ensure_ascii=False))
        courses = _list_in(result)
        if isinstance(courses, list):
            courses = [course for course in courses if not isinstance(course, dict) or course.get('visible', 0) == 1]
        return _read_courses(courses, naming)

    def fetch_courses_info(self, course_ids: list[int], naming: FileNaming) -> list[CourseInfo]:
        """
        Queries the Moodle system for info about courses in a list.
        @param course_ids: A list of courses ids
        @return: A list of courses
        """
        if len(course_ids) == 0 or self.version < FIRST_VERSION_WITH_PUBLIC_COURSES:
            return []

        # Only `id` has an answer for a course that does not exist.
        field = 'id' if len(course_ids) == 1 else 'ids'
        return self.fetch_courses_by_field(field, ','.join(map(str, course_ids)), naming)

    def fetch_courses_by_field(self, field: str, value: str, naming: FileNaming) -> list[CourseInfo]:
        "@param field: One that the Moodle function knows, for example `shortname`"
        result = self.client.post('core_course_get_courses_by_field', {'field': field, 'value': value})
        return _read_courses(_list_in(result), naming)

    def search_courses(
        self, words: str, page: int, courses_per_page: int, naming: FileNaming
    ) -> tuple[list[CourseInfo], int]:
        """
        Does not log a view, and does not say whether the user can open a course.
        @param page: The first one is 0
        @return: The courses of this page, and how many fit in all
        """
        data = {'criterianame': 'search', 'criteriavalue': words, 'page': page, 'perpage': courses_per_page}
        result = self.client.post('core_course_search_courses', data)
        courses = _read_courses(_list_in(result), naming)
        total = result.get('total')
        return courses, max(total if type(total) is int else 0, page * courses_per_page + len(courses))

    def fetch_sections(self, course_id: int) -> list[dict]:
        """
        Fetches the Sections List for a course from the Moodle system
        @param course_id: The id of the requested course.
        @return: The id and the name of every section that has an id
        @raise DamagedAnswerError: The answer is no list
        """
        data = {'courseid': course_id}
        if self.version >= 2015051100:  # 2.9
            data = {
                'courseid': course_id,
                'options[0][name]': 'excludemodules',
                'options[0][value]': 'true',
                'options[1][name]': 'excludecontents',
                'options[1][value]': 'true',
            }
        course_sections = self.client.post('core_course_get_contents', data)
        if not isinstance(course_sections, list):
            raise DamagedAnswerError('Moodle did not answer with a list of sections.')

        # Without its id, a section can not be left out.
        return [
            {'id': section['id'], 'name': clean_section_name(section.get('name'))}
            for section in read_sections(course_sections)
            if _has_id(section)
        ]

    async def async_load_core_contents(
        self, courses: list[Course], ids_missed_last_time: Collection[int] = ()
    ) -> tuple[dict[int, list[dict]], dict[int, Exception]]:
        """
        Loads all course core structures for every given course. Those at which the server fails are tried once more,
        and no further one is asked for when the server wants fewer requests or only fails for some minutes.
        @param ids_missed_last_time: They come first, so that each gets its turn at a server that limits the requests
            of a run, but last when it is about one more try.
        @return: The sections of each course, and the errors of the courses that Moodle refuses or at which the server
            fails. Both by course id.
        @raise Exception: It concerns all courses, for example the login
        """
        total_courses = len(courses)

        if total_courses == 0:
            return {}, {}
        ctr_digits = int(math.log10(total_courses)) + 1

        contents, errors = {}, {}

        end_without_a_course = monotonic() + _MOST_SECONDS_WITHOUT_A_COURSE

        def raise_if_more_requests_are_useless() -> None:
            is_too_late = not contents and monotonic() > end_without_a_course
            for error in errors.values():
                if wants_fewer_requests(error) or (is_too_late and is_fault_of_the_server(error)):
                    raise error

        async def load(course: Course) -> list[dict]:
            return await self._load_course_core(course, raise_if_more_requests_are_useless)

        async def load_or_note_error(ctr: int, course: Course) -> None:
            # Example: [ 5/16] Loaded course core 123 "Best course"
            message = f'[%{ctr_digits}d/%{ctr_digits}d] Loaded course core %d "%s"'
            try:
                contents[course.id] = await run_with_final_message(
                    load, course, message, ctr, total_courses, course.id, course.fullname
                )
            except Exception as error:
                if not is_fault_of_the_server(error) and not is_refusal_of_moodle(error):
                    raise
                errors[course.id] = error

        courses = sorted(courses, key=lambda course: course.id not in ids_missed_last_time)
        await gather_or_cancel(*(load_or_note_error(ctr, course) for ctr, course in enumerate(courses, start=1)))
        if not any(map(wants_fewer_requests, errors.values())):
            failed = [course for course in courses if is_fault_of_the_server(errors.get(course.id))]
            failed.sort(key=lambda course: course.id in ids_missed_last_time)
            await self._try_again(failed, contents, errors)
        return contents, errors

    async def _try_again(
        self, courses: list[Course], contents: dict[int, list[dict]], errors: dict[int, Exception]
    ) -> None:
        """
        One after the other until the server fails once more, because it may only have too much to do.
        @param contents: Gets what arrives now
        @param errors: Loses the courses that arrive now
        """
        if courses:
            await asyncio.sleep(1)
        for course in courses:
            try:
                contents[course.id] = await self._load_course_core(course)
                del errors[course.id]
            except Exception as error:
                if is_refusal_of_moodle(error):
                    errors[course.id] = error
                elif is_fault_of_the_server(error) or isinstance(error, ConnectionError):
                    return
                else:
                    raise

    async def _load_course_core(self, course: Course, on_start: Callable[[], None] = lambda: None) -> list[dict]:
        """
        @param on_start: See async_post_with_server_time()
        @return: Of read_sections()
        @raise DamagedAnswerError: The answer is no list
        """
        course_sections, _ = await self.client.async_post_with_server_time(
            'core_course_get_contents', {'courseid': course.id}, on_start=on_start
        )
        if not isinstance(course_sections, list):
            raise DamagedAnswerError('Moodle did not answer with a list of sections.')
        sections = read_sections(course_sections)
        if any(section['is_damaged'] for section in sections):
            logging.warning(
                'Moodle sent a part of the course %s "%s" that can not be read. Everything else of the course is used,'
                ' and no file of it counts as deleted in this run.',
                course.id,
                course.fullname,
            )
        return sections
