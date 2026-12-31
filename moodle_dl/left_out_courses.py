"""Courses that Moodle does not give to a run, and what the user already knows about them."""

import logging
import sqlite3
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from enum import Enum

from moodle_dl.sqlite_transaction import transaction


class Reason(Enum):
    # The values are saved in the database.
    NOT_SHOWN = 'not_shown'
    NO_ACCESS = 'no_access'
    NO_CONTENT = 'no_content'
    # Of all public courses together
    LIST_REFUSED = 'list_refused'


# Moodle gives no course this id.
ID_OF_THE_WHOLE_LIST = 0


@dataclass(frozen=True)
class LeftOutCourse:
    course_id: int
    reason: Reason
    # The user is enrolled in it.
    is_own: bool = False
    # Empty if nobody knows it
    name: str = ''
    # In English and without secrets
    technical_text: str = ''


@dataclass(frozen=True)
class MissedCourse:
    course_id: int
    # In English and without secrets
    technical_text: str
    # Empty if nobody knows it
    name: str = ''


def whole_list_is_refused(technical_text: str) -> LeftOutCourse:
    return LeftOutCourse(ID_OF_THE_WHOLE_LIST, Reason.LIST_REFUSED, technical_text=technical_text)


class LeftOutCourseStore:
    """
    The table belongs to this class and has no part in the schema version of StateRecorder. It is created when the
    first course is left out. A table that can not be read or written ends no run: then the user is told once more.
    """

    def __init__(self, db_file: str):
        self._db_file = db_file

    def load_known_ids(self) -> set[int]:
        "Those that the last scan left out"
        return self._load_ids('1 = 1')

    def load_ids_to_ask_alone(self) -> set[int]:
        "Those that can make Moodle refuse a question about several courses"
        return self._load_ids('reason IN (?, ?)', Reason.NOT_SHOWN.value, Reason.NO_CONTENT.value)

    def load_notified_ids(self) -> set[int]:
        return self._load_ids('is_notified = 1')

    def load_hidden_ids(self) -> set[int]:
        "Those whose hint the user has closed in the window"
        return self._load_ids('is_hidden = 1')

    def replace(self, left_out: Iterable[LeftOutCourse], kept_ids: Collection[int]) -> None:
        """
        A course that is still left out keeps its marks, also with another reason. All others are forgotten.
        @param kept_ids: Courses of which this scan could not find out anything
        """
        reasons = {course.course_id: course.reason.value for course in left_out}
        try:
            with transaction(self._db_file) as cursor:
                if not reasons and not self._has_table(cursor):
                    return
                cursor.execute(
                    """CREATE TABLE IF NOT EXISTS left_out_courses (
                    course_id INTEGER PRIMARY KEY,
                    reason text NOT NULL,
                    is_notified integer DEFAULT 0 NOT NULL,
                    is_hidden integer DEFAULT 0 NOT NULL
                    );"""
                )
                saved_ids = {course_id for (course_id,) in cursor.execute('SELECT course_id FROM left_out_courses;')}
                cursor.executemany(
                    'DELETE FROM left_out_courses WHERE course_id = ?;',
                    [(course_id,) for course_id in saved_ids - set(reasons) - set(kept_ids)],
                )
                cursor.executemany(
                    """INSERT INTO left_out_courses (course_id, reason) VALUES (?, ?)
                    ON CONFLICT (course_id) DO UPDATE SET reason = excluded.reason;""",
                    list(reasons.items()),
                )
        except sqlite3.Error as error:
            self._report(error)

    def mark_as_notified(self, course_ids: Iterable[int]) -> None:
        self._mark('is_notified', course_ids)

    def mark_as_hidden(self, course_ids: Iterable[int]) -> None:
        self._mark('is_hidden', course_ids)

    def _mark(self, column: str, course_ids: Iterable[int]) -> None:
        try:
            with transaction(self._db_file) as cursor:
                cursor.executemany(
                    f'UPDATE left_out_courses SET {column} = 1 WHERE course_id = ?;',
                    [(course_id,) for course_id in course_ids],
                )
        except sqlite3.Error as error:
            self._report(error)

    def _load_ids(self, condition: str, *values: str) -> set[int]:
        try:
            with transaction(self._db_file) as cursor:
                if not self._has_table(cursor):
                    return set()
                rows = cursor.execute(f'SELECT course_id FROM left_out_courses WHERE {condition};', values)
                return {course_id for (course_id,) in rows}
        except sqlite3.Error as error:
            self._report(error)
            return set()

    @staticmethod
    def _has_table(cursor: sqlite3.Cursor) -> bool:
        cursor.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'left_out_courses';")
        return cursor.fetchone() is not None

    @staticmethod
    def _report(error: sqlite3.Error) -> None:
        logging.warning(
            'The database does not say or can not keep which courses were already reported as left out, so they are'
            ' reported again: %s',
            error,
        )
