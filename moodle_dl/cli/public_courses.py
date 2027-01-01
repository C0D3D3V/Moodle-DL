"""The flags --add-public-course and --remove-public-course. They ask nothing, so that they work in scripts."""

import sys

from moodle_dl.censoring import censor
from moodle_dl.config import ConfigHelper
from moodle_dl.core.errors import LoginNeededError, RequestRejectedError
from moodle_dl.core.public_courses import (
    AddressOfAnotherServerError,
    CourseQuestion,
    CourseState,
    FoundCourse,
    NoAddressOfACourseError,
    NothingTypedError,
    OldMoodleError,
    SearchRefusedError,
    SearchResult,
    check_public_course,
    find_courses,
    parse_question,
)
from moodle_dl.core.session import Session
from moodle_dl.error_text import describe_error
from moodle_dl.types import MoodleDlOpts
from moodle_dl.utils import Log

_NOTES = {
    CourseState.ADDED: ', already added',
    CourseState.NO_ACCESS: ', no access',
    CourseState.OWN: ', you are enrolled',
}


def add_public_courses(config: ConfigHelper, opts: MoodleDlOpts) -> None:
    "@raise SystemExit: At least one course was not added. All others are."
    session = Session(opts, config)
    _exit_if_one_failed([_add(session, text) for text in opts.add_public_courses])


def remove_public_courses(config: ConfigHelper, opts: MoodleDlOpts) -> None:
    "@raise SystemExit: At least one number is not in the list. All others are removed."
    _exit_if_one_failed([_remove(config, course_id) for course_id in opts.remove_public_courses])


def _exit_if_one_failed(successes: list[bool]) -> None:
    if not all(successes):
        sys.exit(1)


def _add(session: Session, text: str) -> bool:
    try:
        question = parse_question(text, session.config.get_moodle_URL())
        course = _choose_course(question, find_courses(session, question))
        return course is not None and _check_and_save(session, course)
    except OSError as error:
        # A ConnectionError is one too.
        problem = _describe_lost_connection(error) if isinstance(error, ConnectionError) else describe_error(error)
    except (ValueError, RuntimeError, LoginNeededError, RequestRejectedError) as error:
        problem = _describe_problem(error)
    Log.error(problem)
    return False


def _describe_lost_connection(error: ConnectionError) -> str:
    return f'Moodle-DL got no answer from your Moodle. Try it again later. {describe_error(error)}'


def _describe_problem(error: Exception) -> str:
    if isinstance(error, NothingTypedError):
        return 'Give a name, an address or a number.'
    if isinstance(error, AddressOfAnotherServerError):
        return (
            f'This address leads to {error.host}, but you are logged in to {error.own_host}. Moodle-DL can only add'
            ' courses from there.'
        )
    if isinstance(error, NoAddressOfACourseError):
        return (
            'This is not the address of a course. Open the course in your browser and copy its address. It has'
            ' course/view.php in it.'
        )
    if isinstance(error, SearchRefusedError):
        return (
            'Your Moodle does not let Moodle-DL search. Use the address of the course from your browser, or its number.'
        )
    if isinstance(error, OldMoodleError):
        return 'Your Moodle is too old for public courses. They need Moodle 3.2 or newer.'
    if isinstance(error, RequestRejectedError):
        return f'Your Moodle has a problem at the moment. Try it again later. {describe_error(error)}'
    return describe_error(error)


def _choose_course(question: CourseQuestion, result: SearchResult) -> FoundCourse | None:
    "@return: None if it is not clear which one is meant. Then the user was told."
    wanted_id = question.course_id
    if wanted_id is not None:
        if result.courses and result.courses[0].course_id == wanted_id:
            return result.courses[0]
        Log.error(f'Moodle shows no course with the number {wanted_id}. It does not exist, or you may not see it.')
        if result.courses:
            # Never added by itself, because a script with a wrong number would get another course.
            print(f'Courses that fit to "{wanted_id}" as a name:')
            _print_courses(result)
        return None
    if not result.courses:
        Log.error(f'Moodle found no course for "{censor(question.words or question.value)}".')
        return None
    if result.total == 1:
        return result.courses[0]
    words = censor(question.words or question.value)
    Log.error(f'Several courses fit to "{words}". Run the command again with the number of the right one:')
    _print_courses(result)
    return None


def _print_courses(result: SearchResult) -> None:
    for course in result.courses:
        category = f' ({course.category})' if course.category else ''
        print(f'{course.course_id}  {course.name}{category}{_NOTES.get(course.state, "")}')
    if result.has_more:
        print(f'and {result.total - len(result.courses)} more')


def _check_and_save(session: Session, course: FoundCourse) -> bool:
    title = f'"{course.name}" (ID {course.course_id})'
    if course.state is CourseState.ADDED:
        Log.success(f'Already added: {title}.')
        return True
    if course.state is CourseState.OWN:
        Log.error(f'You are enrolled in {title}, so it is no public course. Choose it with moodle-dl --config.')
        return False
    if course.state is not CourseState.NO_ACCESS:
        course = check_public_course(session, course)
    if course.state is CourseState.NO_ACCESS:
        Log.error(f'Moodle does not let you see the content of {title} without enrolling. It was not added.')
        return False
    session.config.add_public_course(course.course_id, course.name)
    Log.success(f'Added: {title}. The next run downloads it.')
    return True


def _remove(config: ConfigHelper, course_id: int) -> bool:
    if course_id not in config.get_download_public_course_ids():
        Log.error(f'{course_id} is not among your public courses.')
        return False
    try:
        config.remove_public_course(course_id)
    except OSError as error:
        Log.error(describe_error(error))
        return False
    name = config.get_saved_name_of_course(course_id)
    title = f'"{name}" (ID {course_id})' if name else f'course {course_id}'
    Log.success(f'Removed: {title}. Its files stay.')
    return True
