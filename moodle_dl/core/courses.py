"What Moodle offers to the user who is logged in, and what of it he has chosen."

from moodle_dl.core.session import Session
from moodle_dl.file_naming import NAMING_IN_LISTS
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.types import Course, is_section_excluded
from moodle_dl.utils import PathTools as PT


def fetch_courses(session: Session) -> list[Course]:
    """
    The courses in which the user is enrolled
    @raise LoginNeededError: The Moodle does not know the saved login any more, or it leads to another server
    """
    with MoodleService(session.config, session.opts).recognising_expired_login():
        core_handler, user_id = session.connect()
        return core_handler.fetch_courses(user_id, NAMING_IN_LISTS)


def fetch_all_visible_courses(session: Session) -> list[Course]:
    """
    All courses that the Moodle shows, empty before Moodle 3.2. This can take several minutes. Its full answer is saved
    as all_courses.json beside the database.
    """
    core_handler, _ = session.connect()
    return core_handler.fetch_all_visible_courses(
        NAMING_IN_LISTS, PT.make_path(session.config.get_misc_files_path(), 'all_courses.json')
    )


def fetch_sections(session: Session, course_id: int) -> list[dict]:
    """
    @return: The `id` and the `name` of each section that has an id
    @raise RuntimeError: Moodle did not answer with a list
    """
    if not isinstance(course_id, int) or isinstance(course_id, bool) or course_id < 1:
        raise ValueError('course_id must be a whole number above 0')
    core_handler, _ = session.connect()
    return core_handler.fetch_sections(course_id)


def is_course_chosen(session: Session, course_id: int) -> bool:
    "Of the courses in which the user is enrolled. Public courses have a list of their own."
    config = session.config
    return MoodleService.should_download_course(
        course_id,
        config.get_download_course_ids(),
        config.get_dont_download_course_ids(),
        config.get_course_filter_mode(),
    )


def is_section_chosen(section_id: int, excluded_section_ids: list[int]) -> bool:
    return not is_section_excluded(section_id, excluded_section_ids)
