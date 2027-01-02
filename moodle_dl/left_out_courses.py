"""Courses that a run leaves out although the user wants them, and what he already knows about them."""

import logging
import sqlite3
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from enum import Enum
from time import time

from moodle_dl.sqlite_transaction import fits_into_database, transaction


class Reason(Enum):
    # The values are saved in the database.
    NOT_SHOWN = 'not_shown'
    NO_ACCESS = 'no_access'
    NO_CONTENT = 'no_content'
    SERVER_FAILS = 'server_fails'
    # Of all public courses together
    LIST_REFUSED = 'list_refused'
    LIST_UNREADABLE = 'list_unreadable'
    # Of this course in config.json
    UNREADABLE_OPTIONS = 'unreadable_options'


# The user has to correct config.json, and Moodle has nothing to do with it.
REASONS_IN_CONFIG = (Reason.LIST_UNREADABLE, Reason.UNREADABLE_OPTIONS)
REASONS_OF_THE_WHOLE_LIST = (Reason.LIST_REFUSED, Reason.LIST_UNREADABLE)


# Moodle gives no course this id.
ID_OF_THE_WHOLE_LIST = 0

# Both have to be reached, because runs can be minutes or weeks apart.
_RUNS_UNTIL_A_FAULT_IS_TOLD = 3
_SECONDS_UNTIL_A_FAULT_IS_TOLD = 24 * 60 * 60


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
    # Keys of config.json
    unreadable_options: tuple[str, ...] = ()


def list_of_public_courses_is_unreadable() -> LeftOutCourse:
    return LeftOutCourse(ID_OF_THE_WHOLE_LIST, Reason.LIST_UNREADABLE)


def whole_list_is_refused(technical_text: str) -> LeftOutCourse:
    return LeftOutCourse(ID_OF_THE_WHOLE_LIST, Reason.LIST_REFUSED, technical_text=technical_text)


class LeftOutCourseStore:
    """
    The table belongs to this class and has no part in the schema version of StateRecorder. It is created when the
    first course is left out. A table that can not be read or written ends no run: then the user is told once more. A
    course with a number that does not fit into it, from config.json, is told in each run.
    """

    def __init__(self, db_file: str):
        self._db_file = db_file

    def load_known_ids(self) -> set[int]:
        "Those that the log has explained already"
        return self._load_ids('reason IS NOT NULL')

    def load_ids_with_a_reason_in_config(self) -> set[int]:
        return self._load_ids('reason IN (?, ?)', *(reason.value for reason in REASONS_IN_CONFIG))

    def load_ids_with_a_fault(self) -> set[int]:
        "Those at which the server failed in the last scan"
        return self._load_ids('runs_with_a_fault > 0')

    def load_ids_to_ask_alone(self) -> set[int]:
        "Those that can make Moodle refuse a question about several courses"
        return self._load_ids('reason IN (?, ?)', Reason.NOT_SHOWN.value, Reason.NO_CONTENT.value)

    def load_notified_ids(self) -> set[int]:
        return self._load_ids('is_notified = 1')

    def load_hidden_ids(self) -> set[int]:
        "Those whose hint the user has closed in the window"
        return self._load_ids('is_hidden = 1')

    def update(
        self, refused: Iterable[LeftOutCourse], missed_ids: Collection[int], unknown_ids: Collection[int]
    ) -> set[int]:
        """
        Takes over what a scan has found. A course that is still left out keeps its marks, also with another reason,
        except if config.json is the reason now or was it before. All others are forgotten.
        @param missed_ids: Courses at which the server has failed
        @param unknown_ids: Other courses of which this scan could not find out anything
        @return: The missed ones at which the server has failed for so long that the user has to know it
        """
        reasons = {course.course_id: course.reason.value for course in refused if fits_into_database(course.course_id)}
        missed_ids = set(filter(fits_into_database, missed_ids))
        now = int(time())
        try:
            with transaction(self._db_file) as cursor:
                if not reasons and not missed_ids and not self._has_table(cursor):
                    return set()
                # Without a reason, the user has not been told about the course yet. A fault of the server never
                # replaces one, because load_ids_to_ask_alone() needs it.
                cursor.execute(
                    """CREATE TABLE IF NOT EXISTS left_out_courses (
                    course_id INTEGER PRIMARY KEY,
                    reason text,
                    is_notified integer DEFAULT 0 NOT NULL,
                    is_hidden integer DEFAULT 0 NOT NULL,
                    server_fails_since integer,
                    runs_with_a_fault integer DEFAULT 0 NOT NULL
                    );"""
                )
                saved_ids = {course_id for (course_id,) in cursor.execute('SELECT course_id FROM left_out_courses;')}
                cursor.executemany(
                    'DELETE FROM left_out_courses WHERE course_id = ?;',
                    [(course_id,) for course_id in saved_ids - set(reasons) - missed_ids - set(unknown_ids)],
                )
                in_config = f'({", ".join(repr(reason.value) for reason in REASONS_IN_CONFIG)})'
                cursor.executemany(
                    f"""UPDATE left_out_courses SET is_notified = 0, is_hidden = 0
                    WHERE course_id = ? AND (ifnull(reason, '') IN {in_config}) <> (? IN {in_config});""",
                    list(reasons.items()),
                )
                cursor.executemany(
                    """INSERT INTO left_out_courses (course_id, reason) VALUES (?, ?)
                    ON CONFLICT (course_id) DO UPDATE
                    SET reason = excluded.reason, server_fails_since = NULL, runs_with_a_fault = 0;""",
                    list(reasons.items()),
                )
                # The smaller time counts, because the clock of the computer can have been wrong.
                cursor.executemany(
                    """INSERT INTO left_out_courses (course_id, server_fails_since, runs_with_a_fault) VALUES (?, ?, 1)
                    ON CONFLICT (course_id) DO UPDATE
                    SET server_fails_since = min(ifnull(server_fails_since, excluded.server_fails_since),
                        excluded.server_fails_since),
                    runs_with_a_fault = runs_with_a_fault + 1;""",
                    [(course_id, now) for course_id in missed_ids],
                )
                rows = cursor.execute(
                    'SELECT course_id FROM left_out_courses WHERE runs_with_a_fault >= ? AND server_fails_since < ?;',
                    (_RUNS_UNTIL_A_FAULT_IS_TOLD, now - _SECONDS_UNTIL_A_FAULT_IS_TOLD),
                )
                lasting_ids = {course_id for (course_id,) in rows} & missed_ids
                cursor.executemany(
                    'UPDATE left_out_courses SET reason = ? WHERE course_id = ? AND reason IS NULL;',
                    [(Reason.SERVER_FAILS.value, course_id) for course_id in lasting_ids],
                )
                return lasting_ids
        except sqlite3.Error as error:
            self._report(error)
            return set()

    def mark_as_notified(self, course_ids: Iterable[int]) -> None:
        self._mark('is_notified', course_ids)

    def mark_as_hidden(self, course_ids: Iterable[int]) -> None:
        self._mark('is_hidden', course_ids)

    def _mark(self, column: str, course_ids: Iterable[int]) -> None:
        rows = [(course_id,) for course_id in course_ids if fits_into_database(course_id)]
        if not rows:
            return
        try:
            with transaction(self._db_file) as cursor:
                cursor.executemany(f'UPDATE left_out_courses SET {column} = 1 WHERE course_id = ?;', rows)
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


class PublicCourseStore:
    """
    The courses that were public ones in the last run that saw them. If such a course is in no list any more, the user
    has removed it. A damaged list in config.json looks the same, but the log names that. Not in config.json, where a
    run could overwrite newer settings of another program.
    """

    def __init__(self, db_file: str):
        self._db_file = db_file

    def update(self, public_ids: Collection[int], own_ids: Collection[int]) -> set[int]:
        """
        Writes only what differs, so most runs need no write access.
        @param public_ids: The chosen ones in which the user is not enrolled
        @param own_ids: All courses in which the user is enrolled. If one of them vanishes, he has to hear about it.
        @return: The public ones that the user has removed, also if the database can only be read
        """
        removed_ids = set()
        try:
            with transaction(self._db_file) as cursor:
                known_ids = self._load_ids(cursor)
                removed_ids = known_ids - set(public_ids) - set(own_ids)
                new_ids = set(filter(fits_into_database, public_ids)) - known_ids
                if new_ids:
                    cursor.execute('CREATE TABLE IF NOT EXISTS public_courses (course_id INTEGER PRIMARY KEY);')
                    cursor.executemany(
                        'INSERT OR IGNORE INTO public_courses (course_id) VALUES (?);',
                        [(course_id,) for course_id in new_ids],
                    )
                enrolled_ids = known_ids & set(own_ids)
                if enrolled_ids:
                    cursor.executemany(
                        'DELETE FROM public_courses WHERE course_id = ?;', [(course_id,) for course_id in enrolled_ids]
                    )
        except sqlite3.Error as error:
            logging.warning('The database can not keep which courses are public ones: %s', error)
        return removed_ids

    @staticmethod
    def _load_ids(cursor: sqlite3.Cursor) -> set[int]:
        cursor.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'public_courses';")
        if cursor.fetchone() is None:
            return set()
        return {course_id for (course_id,) in cursor.execute('SELECT course_id FROM public_courses;')}
