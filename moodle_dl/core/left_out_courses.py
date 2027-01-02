"""Tells the user once about the courses that a run has left out."""

import logging
from collections import defaultdict
from collections.abc import Callable, Collection
from dataclasses import replace

from moodle_dl.config_schema import CONFIG
from moodle_dl.database import StateRecorder
from moodle_dl.left_out_courses import (
    REASONS_IN_CONFIG,
    REASONS_OF_THE_WHOLE_LIST,
    LeftOutCourse,
    LeftOutCourseStore,
    Reason,
)
from moodle_dl.moodle.moodle_service import ScannedCourses
from moodle_dl.notifications.notification_service import NotificationService
from moodle_dl.notifications.notifier import notify_about_left_out_courses

_REASONS = {
    Reason.NOT_SHOWN: 'Moodle does not show it. It is gone, or you may not see it.',
    Reason.NO_ACCESS: 'Moodle does not let you see its content.',
    Reason.NO_CONTENT: 'Moodle does not give its content.',
    Reason.SERVER_FAILS: 'Moodle has had a problem with it for more than a day.',
}
_REASONS_IN_BRIEF = {
    Reason.NOT_SHOWN: 'not shown',
    Reason.NO_ACCESS: 'no access',
    Reason.NO_CONTENT: 'no content',
    Reason.SERVER_FAILS: 'server problem',
    Reason.UNREADABLE_OPTIONS: 'unreadable options',
}


def remember_left_out_courses(database: StateRecorder, scanned_courses: ScannedCourses) -> ScannedCourses:
    """
    Call it after a scan that has worked. The log explains each course only the first time.
    @return: The courses at which the server has failed for a long time are left out and not only missed.
    """
    store = LeftOutCourseStore(database.db_file)
    known_ids = store.load_known_ids()
    known_ids_in_config = store.load_ids_with_a_reason_in_config()
    missed_ids = [course.course_id for course in scanned_courses.missed]
    lasting_ids = store.update(scanned_courses.left_out, missed_ids, scanned_courses.ids_without_an_answer)
    missed = [course for course in scanned_courses.missed if course.course_id not in lasting_ids]
    lasting = [course for course in scanned_courses.missed if course.course_id in lasting_ids]
    scanned_courses = replace(scanned_courses.with_more_left_out(lasting), missed=tuple(missed))
    still_left_out = []
    for course in scanned_courses.left_out:
        is_same_kind_of_reason = (course.reason in REASONS_IN_CONFIG) is (course.course_id in known_ids_in_config)
        if course.course_id in known_ids and is_same_kind_of_reason:
            still_left_out.append(_name_briefly(course))
        else:
            logging.warning('%s', _explain(course))
    if still_left_out:
        logging.info('Courses that are still left out: %s.', ', '.join(still_left_out))
    _log_missed_courses(missed)
    return scanned_courses


def find_untold_courses(database: StateRecorder, scanned_courses: ScannedCourses) -> list[LeftOutCourse]:
    "Those that no channel has received yet"
    if not scanned_courses.left_out:
        return []
    notified_ids = LeftOutCourseStore(database.db_file).load_notified_ids()
    return [course for course in scanned_courses.left_out if course.course_id not in notified_ids]


def tell_about_left_out_courses(
    services: list[NotificationService],
    database: StateRecorder,
    scanned_courses: ScannedCourses,
    is_stopped: Callable[[], bool] = lambda: False,
) -> None:
    """
    What no channel receives is sent again after the next run.
    @param is_stopped: Is asked before each channel, because one that hangs can need a minute.
    """
    untold = find_untold_courses(database, scanned_courses)
    if not untold:
        return
    for service in services:
        if is_stopped():
            return
        if notify_about_left_out_courses(service, untold):
            LeftOutCourseStore(database.db_file).mark_as_notified([course.course_id for course in untold])


def find_courses_for_the_hint(database: StateRecorder, scanned_courses: ScannedCourses) -> list[LeftOutCourse]:
    "Without those whose hint the user has closed"
    if not scanned_courses.left_out:
        return []
    hidden_ids = LeftOutCourseStore(database.db_file).load_hidden_ids()
    return [course for course in scanned_courses.left_out if course.course_id not in hidden_ids]


def close_the_hint(database: StateRecorder, courses: Collection[LeftOutCourse]) -> None:
    "It comes back when a course fails that has worked in between."
    LeftOutCourseStore(database.db_file).mark_as_hidden([course.course_id for course in courses])


def _explain(course: LeftOutCourse) -> str:
    if course.reason is Reason.LIST_REFUSED:
        text = (
            'The public courses are left out: Moodle does not answer the question about them. Their files stay as they'
            ' are, and each run tries it again.'
        )
    elif course.reason is Reason.LIST_UNREADABLE:
        text = (
            'The public courses are left out: download_public_course_ids in config.json must be'
            f' {CONFIG["download_public_course_ids"].kind.expected}. Their files stay as they are. Add them again in'
            ' the window under Courses, or correct config.json.'
        )
    elif course.reason is Reason.UNREADABLE_OPTIONS:
        # The wizard only asks about own courses.
        wizard = ', with "moodle-dl --config",' if course.is_own else ''
        return (
            f'The {_kind_of(course)} {_name_in_a_sentence(course)} is left out: {course.technical_text} Its files stay'
            f' as they are. Correct it in the options of the course in the window{wizard} or in config.json.'
        )
    else:
        text = (
            f'The {_kind_of(course)} {_name_in_a_sentence(course)} is left out: {_REASONS[course.reason]} Its files'
            ' stay as they are, and each run tries it again.'
        )
        if course.reason is Reason.SERVER_FAILS:
            text += ' Open it in your browser and tell the support of your university.'
    return f'{text} {course.technical_text}'.strip()


def _kind_of(course: LeftOutCourse) -> str:
    return 'course' if course.is_own else 'public course'


def _name_in_a_sentence(course: LeftOutCourse) -> str:
    return _name(course) if course.name else f'with the ID {course.course_id}'


def _name_briefly(course: LeftOutCourse) -> str:
    if course.reason in REASONS_OF_THE_WHOLE_LIST:
        return 'all public courses'
    reason = _REASONS_IN_BRIEF[course.reason]
    return f'{course.course_id} ({reason})' if course.is_own else f'{course.course_id} (public, {reason})'


def _log_missed_courses(courses: Collection[LeftOutCourse]) -> None:
    names = defaultdict(list)
    for course in courses:
        names[course.technical_text].append(_name(course))
    for technical_text, names_with_this_fault in names.items():
        logging.warning(
            'The server has failed at these courses, so only this run leaves them out: %s. Their files stay as they'
            ' are, and the next run tries it again. %s',
            ', '.join(names_with_this_fault),
            technical_text,
        )


def _name(course: LeftOutCourse) -> str:
    return f'"{course.name}" (ID {course.course_id})' if course.name else f'ID {course.course_id}'
