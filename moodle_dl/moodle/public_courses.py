"""Asks Moodle for the public courses that the user has chosen."""

from collections import deque
from collections.abc import Collection

from moodle_dl.failures import is_fault_of_one_function
from moodle_dl.file_naming import FileNaming
from moodle_dl.moodle.core_handler import CoreHandler, DamagedAnswerError
from moodle_dl.moodle.error_answers import REFUSED_ACCESS
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.types import Course

# So many refusals without any answer mean that Moodle refuses the question itself, whatever the course is.
_MOST_REFUSALS_WITHOUT_AN_ANSWER = 3


def fetch_public_courses(
    core_handler: CoreHandler, course_ids: Collection[int], naming: FileNaming, ids_to_ask_alone: Collection[int] = ()
) -> list[Course]:
    """
    One course that does not exist makes Moodle refuse the question about all of them, see
    docs/moodle-api/search-courses.md. Then each course is asked for alone.
    @param ids_to_ask_alone: Courses that Moodle did not show last time
    @return: The courses that Moodle shows, in the order of course_ids
    @raise Exception: Moodle answers no question about public courses
    """
    if not course_ids:
        return []
    common_ids = [course_id for course_id in course_ids if course_id not in ids_to_ask_alone]
    questions = deque([common_ids] if common_ids else [])
    questions.extend([course_id] for course_id in course_ids if course_id in ids_to_ask_alone)
    found: dict[int, Course] = {}
    refusals: list[Exception] = []
    has_answer = False
    while questions:
        question = questions.popleft()
        try:
            courses = core_handler.fetch_courses_info(question, naming)
        except Exception as error:
            if not _can_be_fault_of_one_course(error):
                raise
            if len(question) > 1:
                questions.extendleft([course_id] for course_id in reversed(question))
                continue
            refusals.append(error)
            if not has_answer and len(refusals) == _MOST_REFUSALS_WITHOUT_AN_ANSWER:
                raise
        else:
            has_answer = True
            found.update({course.id: course for course in courses})
    if not has_answer:
        raise refusals[-1]
    return [found[course_id] for course_id in course_ids if course_id in found]


def _can_be_fault_of_one_course(error: Exception) -> bool:
    if isinstance(error, RequestRejectedError) and error.error_code == REFUSED_ACCESS:
        # It is about the login or the whole function.
        return False
    return isinstance(error, DamagedAnswerError) or is_fault_of_one_function(error)
