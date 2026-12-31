import asyncio
import functools
import json
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from moodle_dl.failures import is_fault_of_one_function
from moodle_dl.file_naming import FileNaming
from moodle_dl.http_connections import gather_or_cancel
from moodle_dl.moodle.request_helper import (
    BadStatusError,
    NoWebServiceError,
    RequestHelper,
    RequestRejectedError,
    RetryableRequestError,
)
from moodle_dl.types import Course
from moodle_dl.utils import run_with_final_message

# 3.2
FIRST_VERSION_WITH_PUBLIC_COURSES = 2016120500
# So many faults without any content mean that every other course would fail too.
_MOST_FAULTS_WITHOUT_AN_ANSWER = 10
_MOST_FAULTS_OF_THE_SECOND_TRY = 3


class DamagedAnswerError(RuntimeError):
    "Moodle did not answer with what was asked for."


class NoAccountError(RuntimeError):
    "The Moodle answers, but does not tell the user id or its version."


@dataclass(frozen=True)
class Account:
    user_id: int
    version_of_the_moodle: int
    # As the Moodle writes it, empty if it does not tell it
    full_name: str = ''


def is_fault_of_the_server(error: Exception) -> bool:
    """
    Whether the server failed before Moodle could say anything about what was asked for. It can pass by itself. A 403
    belongs here too: Moodle sends it only if web services are switched off, otherwise a firewall does. A 404 means
    that the script of the web service is not there.
    """
    return isinstance(error, (BadStatusError, NoWebServiceError, RetryableRequestError)) or (
        isinstance(error, RequestRejectedError) and error.error_code == 'dbconnectionfailed'
    )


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
    return isinstance(entry, dict) and type(entry.get('id')) is int


def _read_courses(answer: Any, naming: FileNaming) -> list[Course]:
    """
    @return: Every course that has an id
    @raise DamagedAnswerError: The answer is no list
    """
    if not isinstance(answer, list):
        raise DamagedAnswerError('Moodle did not answer with a list of courses.')
    courses = [
        Course(course['id'], str(course.get('fullname') or ''), naming=naming) for course in answer if _has_id(course)
    ]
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

    def fetch_courses_info(self, course_ids: list[int], naming: FileNaming) -> list[Course]:
        """
        Queries the Moodle system for info about courses in a list.
        @param course_ids: A list of courses ids
        @return: A list of courses
        """
        if len(course_ids) == 0 or self.version < FIRST_VERSION_WITH_PUBLIC_COURSES:
            return []

        data = {
            # Only `id` has an answer for a course that does not exist.
            "field": "id" if len(course_ids) == 1 else "ids",
            "value": ",".join(list(map(str, course_ids))),
        }

        result = self.client.post('core_course_get_courses_by_field', data)
        return _read_courses(_list_in(result), naming)

    def fetch_sections(self, course_id: int) -> list[dict]:
        """
        Fetches the Sections List for a course from the Moodle system
        @param course_id: The id of the requested course.
        @return: The id and the name of every section that has an id
        @raise RuntimeError: The answer is no list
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
            raise RuntimeError('Moodle did not answer with a list of sections.')

        # Without its id, a section can not be left out.
        return [{'id': section['id'], 'name': section.get('name')} for section in course_sections if _has_id(section)]

    async def async_load_core_contents(
        self, courses: list[Course]
    ) -> tuple[dict[int, list[dict]], dict[int, Exception]]:
        """
        Loads all course core structures for every given course
        @return: The sections of each course, and the errors of the courses that Moodle refuses or at which the server
            fails. Both by course id.
        @raise Exception: It concerns all courses, for example the login
        """
        total_courses = len(courses)

        if total_courses == 0:
            return {}, {}
        ctr_digits = int(math.log10(total_courses)) + 1

        loads = []
        for ctr, course in enumerate(courses):
            # Example: [ 5/16] Loaded course core 123 "Best course"
            loaded_message = (
                f'[%(ctr){ctr_digits}d/%(total){ctr_digits}d] Loaded course core %(course_id)d "%(course_name)s"'
            )

            loads.append(
                functools.partial(
                    run_with_final_message,
                    self.async_load_course_core,
                    course,
                    loaded_message,
                    {
                        'ctr': ctr + 1,
                        'total': total_courses,
                        'course_id': course.id,
                        'course_name': course.fullname,
                    },
                )
            )

        contents, errors = {}, {}

        async def load_or_note_error(course: Course, load: Callable[[], Awaitable[list[dict]]]) -> None:
            try:
                contents[course.id] = await load()
            except Exception as error:
                if not is_fault_of_the_server(error) and not is_refusal_of_moodle(error):
                    raise
                errors[course.id] = error
                faults = sum(map(is_fault_of_the_server, errors.values()))
                if not contents and faults >= _MOST_FAULTS_WITHOUT_AN_ANSWER:
                    raise

        await gather_or_cancel(*map(load_or_note_error, courses, loads))
        if contents:
            await self._try_failed_courses_again(courses, contents, errors)
        return contents, errors

    async def _try_failed_courses_again(
        self, courses: list[Course], contents: dict[int, list[dict]], errors: dict[int, Exception]
    ) -> None:
        """
        One after the other, because the server may only have had too much to do.
        @param contents: Gets what arrives now
        @param errors: Loses the courses that arrive now
        """
        failed = [course for course in courses if _can_be_tried_again(errors.get(course.id))]
        if failed:
            await asyncio.sleep(1)
        faults = 0
        for course in failed:
            try:
                contents[course.id] = await self.async_load_course_core(course)
                del errors[course.id]
            except Exception as error:
                if not is_fault_of_the_server(error) and not is_refusal_of_moodle(error):
                    raise
                errors[course.id] = error
                faults += is_fault_of_the_server(error)
                if faults == _MOST_FAULTS_OF_THE_SECOND_TRY:
                    return

    async def async_load_course_core(self, course: Course) -> list[dict]:
        "@raise DamagedAnswerError: The answer is no list"
        data = {'courseid': course.id}
        course_sections = await self.client.async_post('core_course_get_contents', data)
        if not isinstance(course_sections, list):
            raise DamagedAnswerError('Moodle did not answer with a list of sections.')
        return course_sections


def _can_be_tried_again(error: Exception | None) -> bool:
    "The client has already tried some statuses several times."
    return (
        error is not None
        and is_fault_of_the_server(error)
        and not (isinstance(error, BadStatusError) and error.status in RequestHelper.RETRYABLE_STATUSES)
    )
