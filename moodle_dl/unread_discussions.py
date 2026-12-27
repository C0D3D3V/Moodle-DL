"""Stores which old discussions still have to be read, for moodle_dl.moodle.missed_forum_files."""

import time
from collections.abc import Collection, Iterable
from contextlib import AbstractContextManager
from sqlite3 import Cursor
from typing import NamedTuple

from moodle_dl.sqlite_transaction import transaction


class UnreadDiscussion(NamedTuple):
    # The course module id of the forum
    module_id: int
    discussion_id: int
    subject: str
    # Unix seconds
    created: int


class UnreadDiscussions:
    """
    The tables belong to this class and have no part in the schema version of StateRecorder. Every method can raise
    sqlite3.Error.
    """

    SECONDS_BETWEEN_TRIES = 24 * 60 * 60

    def __init__(self, db_file: str):
        self._db_file = db_file
        with self._transaction() as cursor:
            cursor.execute('CREATE TABLE IF NOT EXISTS listed_forums (module_id INTEGER PRIMARY KEY);')
            cursor.execute(
                """CREATE TABLE IF NOT EXISTS unread_discussions (
                module_id integer NOT NULL,
                discussion_id integer NOT NULL,
                subject text NOT NULL,
                created integer NOT NULL,
                next_try integer DEFAULT 0 NOT NULL,
                PRIMARY KEY (module_id, discussion_id)
                );"""
            )

    def get_ids_of_listed_forums(self) -> set[int]:
        with self._transaction() as cursor:
            return {row[0] for row in cursor.execute('SELECT module_id FROM listed_forums;')}

    def add_forum(self, module_id: int, discussions: Iterable[UnreadDiscussion] = ()) -> None:
        "@param discussions: All that have to be read, because the forum is not listed for this purpose again"
        with self._transaction() as cursor:
            cursor.executemany(
                """INSERT OR IGNORE INTO unread_discussions (module_id, discussion_id, subject, created)
                VALUES (?, ?, ?, ?);""",
                discussions,
            )
            cursor.execute('INSERT OR IGNORE INTO listed_forums (module_id) VALUES (?);', (module_id,))

    def get_due(self) -> list[UnreadDiscussion]:
        "@return: Without those that could not be read lately"
        with self._transaction() as cursor:
            cursor.execute(
                """SELECT module_id, discussion_id, subject, created FROM unread_discussions
                WHERE next_try <= ? ORDER BY rowid;""",
                (int(time.time()),),
            )
            return [UnreadDiscussion(*row) for row in cursor.fetchall()]

    def remove(self, discussions: Collection[UnreadDiscussion]) -> None:
        with self._transaction() as cursor:
            cursor.executemany(
                'DELETE FROM unread_discussions WHERE module_id = ? AND discussion_id = ?;',
                [(discussion.module_id, discussion.discussion_id) for discussion in discussions],
            )

    def postpone(self, discussions: Collection[UnreadDiscussion]) -> None:
        next_try = int(time.time()) + self.SECONDS_BETWEEN_TRIES
        with self._transaction() as cursor:
            cursor.executemany(
                'UPDATE unread_discussions SET next_try = ? WHERE module_id = ? AND discussion_id = ?;',
                [(next_try, discussion.module_id, discussion.discussion_id) for discussion in discussions],
            )

    def _transaction(self) -> AbstractContextManager[Cursor]:
        return transaction(self._db_file)
