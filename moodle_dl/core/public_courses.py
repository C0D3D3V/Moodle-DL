"""
Courses that a student can open without being enrolled: finds them by what the user typed, checks them, and says how the
chosen ones are doing. ConfigHelper saves the choice. Nobody is enrolled, and no view is logged.
"""

import logging
import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from enum import Enum, auto
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, parse_qs, unquote, urlsplit

from moodle_dl.censoring import censor
from moodle_dl.core.errors import LoginNeededError, RequestRejectedError
from moodle_dl.core.moved_folder import DATABASE_NAME
from moodle_dl.core.public_settings import plain_text
from moodle_dl.core.session import Session
from moodle_dl.database import StateRecorder
from moodle_dl.error_text import describe_error
from moodle_dl.file_naming import NAMING_IN_LISTS
from moodle_dl.left_out_courses import LeftOutCourseStore
from moodle_dl.moodle.core_handler import (
    FIRST_VERSION_WITH_PUBLIC_COURSES,
    CoreHandler,
    CourseInfo,
    is_fault_of_the_server,
    is_refusal_of_moodle,
)
from moodle_dl.moodle.error_answers import NO_ACCESS_TO_THE_COURSE
from moodle_dl.moodle.hosts import host_and_port, is_other_server, is_same_host
from moodle_dl.moodle.login_guard import LOOKS_LIKE_A_TOKEN
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.public_courses import fetch_public_courses
from moodle_dl.types import MoodleURL

COURSES_PER_PAGE = 20

# Below the address of the Moodle. enrol/index.php is where a student lands who is not enrolled.
_PAGES_OF_A_COURSE = ('course/view.php', 'enrol/index.php', 'course/info.php')
_PAGE_OF_A_COURSE = re.compile(rf'(.*/)({"|".join(map(re.escape, _PAGES_OF_A_COURSE))})')
# Only course/view.php knows them. Here with the names of the fields in core_course_get_courses_by_field.
_OTHER_WAYS_TO_NAME_A_COURSE = {'name': 'shortname', 'idnumber': 'idnumber'}
# More than any id of a Moodle has
_MOST_DIGITS = 18
_NO_ADDRESS_OF_A_COURSE = 'This is not the address of a course.'
_LONGEST_CATEGORY = 200
# A key in an address, also of another server, or the coded part of a login link, which holds both tokens. A name of a
# course can have "key=" in it, but not behind one of these signs.
_KEY_OR_LOGIN_LINK = re.compile(r'[?&;#](key|password|userprivateaccesskey)=|[a-z0-9+/]{64}', re.IGNORECASE)


class UnusableTextError(ValueError):
    "What the user typed leads to no question for the Moodle. No message repeats it, because it can hold a secret."


class NothingTypedError(UnusableTextError):
    pass


class AddressOfAnotherServerError(UnusableTextError):
    def __init__(self, host: str, own_host: str) -> None:
        super().__init__(f'The address leads to {host} and not to {own_host}.')
        self.host = host
        self.own_host = own_host


class NoAddressOfACourseError(UnusableTextError):
    pass


class OldMoodleError(RuntimeError):
    "The Moodle does not know public courses."


class SearchRefusedError(RuntimeError):
    "The Moodle does not let an app search by name. Questions for a number can still work."


class CourseState(Enum):
    CAN_BE_ADDED = auto()
    ADDED = auto()
    NO_ACCESS = auto()
    # The user is enrolled in it.
    OWN = auto()
    # Only check_public_course() can find it out.
    UNKNOWN = auto()


@dataclass(frozen=True)
class FoundCourse:
    course_id: int
    name: str
    # Empty if the Moodle does not say it
    category: str
    state: CourseState


@dataclass(frozen=True)
class CourseQuestion:
    "What the user typed"

    # For core_course_get_courses_by_field. Empty for a search by name.
    field: str = ''
    value: str = ''
    words: str = ''

    @property
    def course_id(self) -> int | None:
        return int(self.value) if self.field == 'id' else None


@dataclass(frozen=True)
class SearchResult:
    question: CourseQuestion
    courses: tuple[FoundCourse, ...]
    # Also those that are not in `courses` yet
    total: int
    own_ids: frozenset[int]
    next_page: int = 1

    @property
    def has_more(self) -> bool:
        return self.total > len(self.courses)


class ProblemOfAChosenCourse(Enum):
    NOT_SHOWN = auto()
    NO_ACCESS = auto()
    # Not really one: the user is enrolled by now.
    OWN = auto()


@dataclass(frozen=True)
class ChosenPublicCourse:
    course_id: int
    # Empty if nobody knows it
    name: str
    problem: ProblemOfAChosenCourse | None = None


@dataclass(frozen=True)
class ChosenPublicCourses:
    courses: tuple[ChosenPublicCourse, ...] = ()
    # False if the Moodle does not say how they are doing
    are_checked: bool = True
    is_moodle_too_old: bool = False


def parse_question(text: str, moodle_url: MoodleURL) -> CourseQuestion:
    """
    Recognises an address, a number or a name. An address is never requested, only its number or short name is used.
    @raise UnusableTextError: One of its three kinds
    """
    text = text.strip()
    if not text:
        raise NothingTypedError('Nothing was typed.')
    if _is_course_number(text):
        return CourseQuestion('id', str(int(text)), text)
    if _is_address(text, moodle_url):
        return _parse_address(text, moodle_url)
    if LOOKS_LIKE_A_TOKEN.search(text) or _KEY_OR_LOGIN_LINK.search(text) or censor(text) != text:
        raise NoAddressOfACourseError(_NO_ADDRESS_OF_A_COURSE)
    return CourseQuestion(words=text)


def find_courses(session: Session, question: CourseQuestion) -> SearchResult:
    """
    @return: For a number, the course with this number first, then what the search by name finds
    @raise OldMoodleError, SearchRefusedError, LoginNeededError:
    """
    with MoodleService(session.config, session.opts).recognising_expired_login():
        core_handler, user_id = _connect(session)
        named: list[CourseInfo] = []
        if question.field:
            named = core_handler.fetch_courses_by_field(question.field, question.value, NAMING_IN_LISTS)
        found, total = [], 0
        if question.words:
            try:
                found, total = _search(session, core_handler, question, page=0)
            except Exception as error:
                is_known = isinstance(error, SearchRefusedError) or is_fault_of_the_server(error)
                if not question.field or not is_known:
                    raise
                logging.warning('The search by name did not work: %s', describe_error(error))
        named_ids = {course.id for course in named}
        others = [course for course in found if course.id not in named_ids]
        own_ids = frozenset(course.id for course in core_handler.fetch_courses(user_id, NAMING_IN_LISTS))
        openable_ids = _find_openable_ids(core_handler, others, own_ids)
        openable_ids.update({course.id: course.can_be_opened for course in named})
        return SearchResult(
            question=question,
            courses=_describe_found_courses(session, [*named, *others], own_ids, openable_ids),
            total=len(named) + total - (len(found) - len(others)),
            own_ids=own_ids,
        )


def find_more_courses(session: Session, result: SearchResult) -> SearchResult:
    "@return: All courses of `result` and those of the next page"
    with MoodleService(session.config, session.opts).recognising_expired_login():
        core_handler, _ = _connect(session)
        found, _ = _search(session, core_handler, result.question, result.next_page)
        known_ids = {course.course_id for course in result.courses}
        new = [course for course in found if course.id not in known_ids]
        openable_ids = _find_openable_ids(core_handler, new, result.own_ids)
        courses = (*result.courses, *_describe_found_courses(session, new, result.own_ids, openable_ids))
        return replace(
            result,
            courses=courses,
            # The Moodle can count courses that it does not list.
            total=max(len(courses), result.total - (len(found) - len(new))) if found else len(courses),
            next_page=result.next_page + 1,
        )


def check_public_course(session: Session, course: FoundCourse) -> FoundCourse:
    """
    Asks for the content of the course, because only its answer is certain. Saves nothing.
    @return: With the state CAN_BE_ADDED or NO_ACCESS
    @raise Exception: The Moodle gives no answer, or the course is broken
    """
    if course.state is CourseState.OWN:
        raise ValueError('A course in which the user is enrolled is no public course.')
    with MoodleService(session.config, session.opts).recognising_expired_login():
        core_handler, _ = _connect(session)
        try:
            core_handler.fetch_sections(course.course_id)
        except RequestRejectedError as error:
            if error.error_code != NO_ACCESS_TO_THE_COURSE:
                raise
            return replace(course, state=CourseState.NO_ACCESS)
        return replace(course, state=CourseState.CAN_BE_ADDED)


def fetch_chosen_public_courses(session: Session, own_names: Mapping[int, str]) -> ChosenPublicCourses:
    """
    Does not ask for their content, so a course can have another problem that only a scan finds.
    @param own_names: Of the courses in which the user is enrolled, by course id
    @raise LoginNeededError:
    """
    course_ids = list(dict.fromkeys(session.config.get_download_public_course_ids()))
    asked_ids = [course_id for course_id in course_ids if course_id not in own_names]
    shown, answered_ids, is_too_old = {}, set(), False
    try:
        if asked_ids:
            shown, answered_ids = _ask_for_chosen_courses(session, asked_ids)
    except LoginNeededError:
        raise
    except OldMoodleError:
        is_too_old = True
    except (RequestRejectedError, RuntimeError, ConnectionError, ValueError) as error:
        logging.warning('Moodle does not answer the question about public courses: %s', describe_error(error))

    def describe(course_id: int) -> ChosenPublicCourse:
        info = shown.get(course_id)
        name = (info.fullname if info else '') or own_names.get(course_id) or _find_saved_name(session, course_id)
        problem = None
        if course_id in own_names:
            problem = ProblemOfAChosenCourse.OWN
        elif course_id in answered_ids and info is None:
            problem = ProblemOfAChosenCourse.NOT_SHOWN
        elif info is not None and not info.can_be_opened:
            problem = ProblemOfAChosenCourse.NO_ACCESS
        return ChosenPublicCourse(course_id, name, problem)

    are_checked = bool(answered_ids) or not asked_ids
    return ChosenPublicCourses(tuple(map(describe, course_ids)), are_checked, is_too_old)


def _is_course_number(text: str) -> bool:
    return text.isascii() and text.isdecimal() and len(text) <= _MOST_DIGITS


def _is_address(text: str, moodle_url: MoodleURL) -> bool:
    if '://' in text:
        return True
    return len(text.split()) == 1 and (('.php' in text and '/' in text) or _begins_with_host_of(text, moodle_url))


def _begins_with_host_of(text: str, moodle_url: MoodleURL) -> bool:
    return is_same_host(MoodleURL(False, re.split(r'[/:?#]', text, maxsplit=1)[0], '/'), moodle_url)


def _complete_address(text: str, moodle_url: MoodleURL) -> str:
    "@return: With the scheme, and with the host if only the end of an address of this Moodle was typed"
    if '://' in text:
        return text
    page = text.lstrip('/')
    if not page.startswith(_PAGES_OF_A_COURSE):
        page = page.removeprefix(moodle_url.path.lstrip('/'))
    if page.startswith(_PAGES_OF_A_COURSE):
        return moodle_url.url_base + page
    return f'{moodle_url.scheme}{text}'


def _site_of(parts: SplitResult, path: str) -> MoodleURL:
    """
    Without user name and password
    @raise ValueError: The port is no number
    """
    host = (parts.hostname or '').rstrip('.')
    domain = f'[{host}]' if ':' in host else host
    return MoodleURL(parts.scheme == 'http', domain if parts.port is None else f'{domain}:{parts.port}', path)


def _parse_address(text: str, moodle_url: MoodleURL) -> CourseQuestion:
    no_course = NoAddressOfACourseError(_NO_ADDRESS_OF_A_COURSE)
    own = urlsplit(moodle_url.url_base)
    try:
        parts = urlsplit(_complete_address(text, moodle_url))
        site = _site_of(parts, parts.path)
        # The message about another server shows the host, and a token or a part of a password is none.
        MoodleService.parse_moodle_url(f'{parts.scheme}://{site.domain}{parts.path}')
        host, own_host = host_and_port(site), host_and_port(moodle_url)
        is_other = is_other_server(moodle_url, site)
    except ValueError:
        raise no_course from None
    if not host or (is_other and '://' not in text and '.' not in host):
        raise no_course
    if is_other:
        raise AddressOfAnotherServerError(host, own_host)
    page = _PAGE_OF_A_COURSE.fullmatch(unquote(parts.path))
    if page is None:
        raise no_course
    if page[1].rstrip('/') != unquote(own.path).rstrip('/'):
        raise AddressOfAnotherServerError(f'{host}{page[1]}'.rstrip('/'), f'{own_host}{own.path}'.rstrip('/'))
    values = {name: value[-1].strip() for name, value in parse_qs(parts.query).items()}
    if _is_course_number(values.get('id', '')):
        return CourseQuestion('id', str(int(values['id'])))
    if page[2] == 'course/view.php':
        for name, field in _OTHER_WAYS_TO_NAME_A_COURSE.items():
            if values.get(name):
                return CourseQuestion(field, values[name])
    raise no_course


def _connect(session: Session) -> tuple[CoreHandler, int]:
    core_handler, user_id = session.connect()
    if core_handler.version < FIRST_VERSION_WITH_PUBLIC_COURSES:
        raise OldMoodleError('Public courses need Moodle 3.2 or later.')
    return core_handler, user_id


def _search(
    session: Session, core_handler: CoreHandler, question: CourseQuestion, page: int
) -> tuple[list[CourseInfo], int]:
    try:
        # Here, because an expired login would look like a refused function.
        with MoodleService(session.config, session.opts).recognising_expired_login():
            return core_handler.search_courses(question.words, page, COURSES_PER_PAGE, NAMING_IN_LISTS)
    except Exception as error:
        if not is_refusal_of_moodle(error):
            raise
        logging.warning('Moodle does not let Moodle-DL search for courses: %s', describe_error(error))
        raise SearchRefusedError(describe_error(error)) from error


def _find_openable_ids(core_handler: CoreHandler, courses: list[CourseInfo], own_ids: Iterable[int]) -> dict[int, bool]:
    "@return: Whether the user can open a course, by course id. Without those that the Moodle says nothing about"
    course_ids = [course.id for course in courses if course.id not in own_ids]
    if not course_ids:
        return {}
    try:
        answer = core_handler.fetch_courses_info(course_ids, NAMING_IN_LISTS)
    except Exception as error:
        if not is_refusal_of_moodle(error) and not is_fault_of_the_server(error):
            raise
        logging.warning('Moodle does not say which courses you can open: %s', describe_error(error))
        return {}
    return {course.id: course.can_be_opened for course in answer}


def _describe_found_courses(
    session: Session, courses: list[CourseInfo], own_ids: Iterable[int], openable_ids: dict[int, bool]
) -> tuple[FoundCourse, ...]:
    added_ids = set(session.config.get_download_public_course_ids())
    if session.config.get_course_filter_mode() == 'blacklist':
        # No run downloads them. Adding such a course again repairs that.
        added_ids.difference_update(session.config.get_dont_download_course_ids())

    def find_state(course_id: int) -> CourseState:
        if course_id in own_ids:
            return CourseState.OWN
        if course_id in added_ids:
            return CourseState.ADDED
        if course_id not in openable_ids:
            return CourseState.UNKNOWN
        return CourseState.CAN_BE_ADDED if openable_ids[course_id] else CourseState.NO_ACCESS

    return tuple(
        FoundCourse(course.id, course.fullname, plain_text(course.category, _LONGEST_CATEGORY), find_state(course.id))
        for course in courses
    )


def _ask_for_chosen_courses(session: Session, course_ids: list[int]) -> tuple[dict[int, CourseInfo], set[int]]:
    """
    @return: The shown ones, and the ids of all about which the Moodle said something
    @raise OldMoodleError:
    """
    core_handler, _ = _connect(session)
    ids_to_ask_alone = _read_from_database(
        session, lambda database: LeftOutCourseStore(database.db_file).load_ids_to_ask_alone(), otherwise=set()
    )
    with MoodleService(session.config, session.opts).recognising_expired_login():
        answer = fetch_public_courses(core_handler, course_ids, NAMING_IN_LISTS, ids_to_ask_alone)
    shown = {course.id: course for course in answer.shown}
    return shown, set(course_ids) - set(answer.faults) - set(answer.refusals)


def _read_from_database(session: Session, read: Callable[[StateRecorder], Any], otherwise: Any) -> Any:
    "@return: `otherwise` if there is no database, or if it can not be read"
    if not (Path(session.config.get_misc_files_path()) / DATABASE_NAME).is_file():
        return otherwise
    try:
        return read(session.open_database())
    except (RuntimeError, sqlite3.Error, OverflowError) as error:
        logging.warning('The database could not be asked about public courses: %s', describe_error(error))
        return otherwise


def _find_saved_name(session: Session, course_id: int) -> str:
    return session.config.get_saved_name_of_course(course_id) or _read_from_database(
        session, lambda database: database.get_name_of_course(course_id), otherwise=''
    )
