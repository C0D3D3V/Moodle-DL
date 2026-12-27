"""Stores which old discussions still have to be fetched, for moodle_dl.moodle.missed_forum_files."""

import time
from collections.abc import Collection, Iterable
from contextlib import AbstractContextManager
from sqlite3 import Cursor
from typing import NamedTuple

from moodle_dl.sqlite_transaction import transaction


class QueuedDiscussion(NamedTuple):
    # The course module id of the forum
    module_id: int
    discussion_id: int
    subject: str
    # Unix seconds
    created: int


class DiscussionQueue:
    """
    The tables belong to this class and have no part in the schema version of StateRecorder. They are created on first
    use. Every method can raise sqlite3.Error.
    """

    def __init__(self, db_file: str):
        self._db_file = db_file
        self._has_tables = False

    def get_ids_of_listed_forums(self) -> set[int]:
        with self._transaction() as cursor:
            return {row[0] for row in cursor.execute('SELECT module_id FROM listed_forums;')}

    def add_forum(self, module_id: int, discussions: Iterable[QueuedDiscussion] = ()) -> None:
        "@param discussions: All that have to be fetched, because the forum is not listed for this purpose again"
        with self._transaction() as cursor:
            cursor.executemany(
                """INSERT OR IGNORE INTO discussion_queue (module_id, discussion_id, subject, created)
                VALUES (?, ?, ?, ?);""",
                discussions,
            )
            cursor.execute('INSERT OR IGNORE INTO listed_forums (module_id) VALUES (?);', (module_id,))

    def get_due(self) -> list[QueuedDiscussion]:
        "@return: Without those that failed lately. Those that never failed come first, so failures block no others"
        with self._transaction() as cursor:
            cursor.execute(
                """SELECT module_id, discussion_id, subject, created FROM discussion_queue
                WHERE next_try <= ? ORDER BY next_try, rowid;""",
                (int(time.time()),),
            )
            return [QueuedDiscussion(*row) for row in cursor.fetchall()]

    def remove(self, discussions: Collection[QueuedDiscussion]) -> None:
        with self._transaction() as cursor:
            cursor.executemany(
                'DELETE FROM discussion_queue WHERE module_id = ? AND discussion_id = ?;',
                [(discussion.module_id, discussion.discussion_id) for discussion in discussions],
            )

    def postpone(self, discussions: Collection[QueuedDiscussion], seconds: int) -> None:
        next_try = int(time.time()) + seconds
        with self._transaction() as cursor:
            cursor.executemany(
                'UPDATE discussion_queue SET next_try = ? WHERE module_id = ? AND discussion_id = ?;',
                [(next_try, discussion.module_id, discussion.discussion_id) for discussion in discussions],
            )

    def _transaction(self) -> AbstractContextManager[Cursor]:
        if not self._has_tables:
            self._create_tables()
            self._has_tables = True
        return transaction(self._db_file)

    def _create_tables(self) -> None:
        with transaction(self._db_file) as cursor:
            cursor.execute('CREATE TABLE IF NOT EXISTS listed_forums (module_id INTEGER PRIMARY KEY);')
            cursor.execute(
                """CREATE TABLE IF NOT EXISTS discussion_queue (
                module_id integer NOT NULL,
                discussion_id integer NOT NULL,
                subject text NOT NULL,
                created integer NOT NULL,
                next_try integer DEFAULT 0 NOT NULL,
                PRIMARY KEY (module_id, discussion_id)
                );"""
            )
