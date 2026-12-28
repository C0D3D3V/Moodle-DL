"What Moodle offers to the user who is logged in."

from moodle_dl.core.session import Session
from moodle_dl.types import Course
from moodle_dl.utils import PathTools as PT


def fetch_courses(session: Session) -> list[Course]:
    "The courses in which the user is enrolled"
    core_handler, user_id = session.connect()
    return core_handler.fetch_courses(user_id)


def fetch_all_visible_courses(session: Session) -> list[Course]:
    """
    All courses that the Moodle shows, empty before Moodle 3.2. This can take several minutes. Its full answer is saved
    as all_courses.json beside the database.
    """
    core_handler, _ = session.connect()
    return core_handler.fetch_all_visible_courses(
        PT.make_path(session.config.get_misc_files_path(), 'all_courses.json')
    )


def fetch_sections(session: Session, course_id: int) -> list[dict]:
    "@return: The `id` and the `name` of each section"
    if not isinstance(course_id, int) or isinstance(course_id, bool) or course_id < 1:
        raise ValueError('course_id must be a whole number above 0')
    core_handler, _ = session.connect()
    return core_handler.fetch_sections(course_id)
