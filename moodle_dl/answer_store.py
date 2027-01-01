"""Stores answers of Moodle in the state database, for moodle_dl.moodle.remembered_answers."""

import json
import time
from collections.abc import Collection
from contextlib import AbstractContextManager
from sqlite3 import Cursor
from typing import NamedTuple

from moodle_dl.sqlite_transaction import transaction

SECONDS_PER_DAY = 24 * 60 * 60
# In the place of a user id, for what belongs to the archive. Moodle counts its users from 1.
ALL_USERS = 0


class StoredAnswer(NamedTuple):
    # None if the entry is damaged
    answer: dict | None
    must_be_fetched_again: bool


class AnswerStore:
    """
    The answers belong to one user of one site. Every method can raise sqlite3.Error. The table belongs to this class
    and has no part in the schema version of StateRecorder. It is created on first use.
    """

    def __init__(self, db_file: str, site_url: str, user_id: int):
        self.db_file = db_file
        self._owner = {'site_url': site_url, 'user_id': user_id}
        self._has_table = False

    def for_all_users(self) -> 'AnswerStore':
        "What is stored there is never too old, and another user of the same archive has it too."
        return AnswerStore(self.db_file, self._owner['site_url'], ALL_USERS)

    def save(
        self, module_id: int, request: str, answer: dict, includes_changes_until: int, must_be_fetched_again: bool
    ) -> None:
        "@param includes_changes_until: Unix seconds of the server"
        with self._transaction() as cursor:
            cursor.execute(
                """INSERT OR REPLACE INTO remembered_answers (site_url, user_id, module_id, request, answer,
                includes_changes_until, must_be_fetched_again, last_used)
                VALUES (:site_url, :user_id, :module_id, :request, :answer, :includes_changes_until,
                :must_be_fetched_again, :now);""",
                {
                    **self._owner,
                    'module_id': module_id,
                    'request': request,
                    'answer': json.dumps(answer),
                    'includes_changes_until': includes_changes_until,
                    'must_be_fetched_again': must_be_fetched_again,
                    'now': int(time.time()),
                },
            )

    def load(self, module_id: int, request: str) -> StoredAnswer | None:
        with self._transaction() as cursor:
            cursor.execute(
                """SELECT answer, must_be_fetched_again FROM remembered_answers WHERE site_url = :site_url
                AND user_id = :user_id AND module_id = :module_id AND request = :request;""",
                {**self._owner, 'module_id': module_id, 'request': request},
            )
            row = cursor.fetchone()
        return None if row is None else StoredAnswer(_parse_answer(row[0]), bool(row[1]))

    def load_of_all_modules(self, request: str) -> dict[int, dict | None]:
        "@return: The answers by course module id, None for a damaged one"
        with self._transaction() as cursor:
            cursor.execute(
                """SELECT module_id, answer FROM remembered_answers
                WHERE site_url = :site_url AND user_id = :user_id AND request = :request;""",
                {**self._owner, 'request': request},
            )
            return {module_id: _parse_answer(answer) for module_id, answer in cursor}

    def load_times(self) -> dict[int, int]:
        "@return: Since when a change matters, by course module id. Answers that are fetched again anyway do not count."
        with self._transaction() as cursor:
            cursor.execute(
                """SELECT module_id, MIN(includes_changes_until) FROM remembered_answers
                WHERE site_url = :site_url AND user_id = :user_id AND must_be_fetched_again = 0 GROUP BY module_id;""",
                self._owner,
            )
            return dict(cursor.fetchall())

    def mark_to_be_fetched_again(self, module_ids: Collection[int]) -> None:
        with self._transaction() as cursor:
            cursor.executemany(
                """UPDATE remembered_answers SET must_be_fetched_again = 1
                WHERE site_url = :site_url AND user_id = :user_id AND module_id = :module_id;""",
                [{**self._owner, 'module_id': module_id} for module_id in module_ids],
            )

    def mark_as_used(self, answers: Collection[tuple[int, str]]) -> None:
        "@param answers: The course module id and the request of each answer"
        with self._transaction() as cursor:
            cursor.executemany(
                """UPDATE remembered_answers SET last_used = :now WHERE site_url = :site_url
                AND user_id = :user_id AND module_id = :module_id AND request = :request;""",
                [
                    {**self._owner, 'now': int(time.time()), 'module_id': module_id, 'request': request}
                    for module_id, request in answers
                ],
            )

    def delete_unused_for(self, days: int) -> None:
        """
        Delete old answers of each user and site, but nothing that is stored for all users. The last one stays, so that
        no later one gets its rowid again.
        """
        with self._transaction() as cursor:
            cursor.execute(
                """DELETE FROM remembered_answers
                WHERE last_used < ? AND user_id != ? AND rowid < (SELECT MAX(rowid) FROM remembered_answers);""",
                (int(time.time()) - days * SECONDS_PER_DAY, ALL_USERS),
            )

    def _transaction(self) -> AbstractContextManager[Cursor]:
        if not self._has_table:
            self._create_table()
            self._has_table = True
        return transaction(self.db_file)

    def _create_table(self) -> None:
        with transaction(self.db_file) as cursor:
            cursor.execute(
                """CREATE TABLE IF NOT EXISTS remembered_answers (
                site_url text NOT NULL,
                user_id integer NOT NULL,
                module_id integer NOT NULL,
                request text NOT NULL,
                answer text NOT NULL,
                includes_changes_until integer NOT NULL,
                must_be_fetched_again integer NOT NULL,
                last_used integer NOT NULL,
                PRIMARY KEY (site_url, user_id, module_id, request)
                );"""
            )


def _parse_answer(text: str) -> dict | None:
    try:
        answer = json.loads(text)
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None
