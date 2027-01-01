"""Asks Moodle for the public courses that the user has chosen."""

from collections import deque
from collections.abc import Collection
from dataclasses import dataclass, field
from time import sleep

from moodle_dl.file_naming import FileNaming
from moodle_dl.moodle.core_handler import (
    CoreHandler,
    is_fault_of_the_server,
    is_refusal_of_moodle,
    wants_fewer_requests,
)
from moodle_dl.moodle.error_answers import REFUSED_ACCESS
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.types import Course

# So many refusals without any answer mean that Moodle refuses the question itself, whatever the course is.
_MOST_REFUSALS_WITHOUT_AN_ANSWER = 4
# After so many faults of the server it is left alone.
_MOST_FAULTS = 3


@dataclass
class PublicCourses:
    "Moodle does not list a course that is in none of the three."

    # In the order of the question
    shown: list[Course] = field(default_factory=list)
    # What Moodle answered when it was asked for this course alone, by course id
    refusals: dict[int, Exception] = field(default_factory=dict)
    # Of the server, by course id. They say nothing about the course.
    faults: dict[int, Exception] = field(default_factory=dict)


def fetch_public_courses(
    core_handler: CoreHandler, course_ids: Collection[int], naming: FileNaming, ids_to_ask_alone: Collection[int] = ()
) -> PublicCourses:
    """
    One course that does not exist makes Moodle refuse the question about all of them, see
    docs/moodle-api/search-courses.md. Then each course is asked for alone. A fault of the server is no reason for
    that, because more questions would only make it worse.
    @param ids_to_ask_alone: Courses that Moodle did not give last time
    @raise Exception: Moodle refuses every question about public courses, or the error concerns all courses
    """
    result = PublicCourses()
    common_ids = [course_id for course_id in course_ids if course_id not in ids_to_ask_alone]
    questions = deque([common_ids] if common_ids else [])
    questions.extend([course_id] for course_id in course_ids if course_id in ids_to_ask_alone)
    found: dict[int, Course] = {}
    has_answer = False
    number_of_faults = 0
    while questions:
        question = questions.popleft()
        try:
            courses = _ask_twice(core_handler, question, naming)
        except Exception as error:
            if is_fault_of_the_server(error):
                result.faults.update(dict.fromkeys(question, error))
                number_of_faults += 1
                if number_of_faults == _MOST_FAULTS or wants_fewer_requests(error):
                    result.faults.update((course_id, error) for unasked in questions for course_id in unasked)
                    break
                continue
            if not is_refusal_of_moodle(error) or _concerns_the_whole_function(error):
                raise
            if len(question) > 1:
                # The last one first. Otherwise some broken courses at the start would look like a refused function.
                questions.extendleft([course_id] for course_id in (*reversed(question[:-1]), question[-1]))
                continue
            result.refusals[question[0]] = error
            if not has_answer and len(result.refusals) == _MOST_REFUSALS_WITHOUT_AN_ANSWER:
                raise
        else:
            has_answer = True
            found.update({course.id: course for course in courses})
    if result.refusals and not has_answer and not result.faults:
        raise next(iter(result.refusals.values()))
    result.shown = [found[course_id] for course_id in course_ids if course_id in found]
    return result


def _ask_twice(core_handler: CoreHandler, course_ids: list[int], naming: FileNaming) -> list[Course]:
    "The second time only after a fault of the server that can pass at once"
    try:
        return core_handler.fetch_courses_info(course_ids, naming)
    except Exception as error:
        if not is_fault_of_the_server(error) or wants_fewer_requests(error):
            raise
    sleep(1)
    return core_handler.fetch_courses_info(course_ids, naming)


def _concerns_the_whole_function(error: Exception) -> bool:
    "Or the login"
    return isinstance(error, RequestRejectedError) and error.error_code == REFUSED_ACCESS
