"""Stores answers of Moodle in the state database, for moodle_dl.moodle.remembered_answers."""

import contextlib
import json
import time
from collections.abc import Callable, Collection
from contextlib import AbstractContextManager
from sqlite3 import Cursor
from typing import NamedTuple

from moodle_dl.sqlite_transaction import transaction

SECONDS_PER_DAY = 24 * 60 * 60
# Stands in the place of a request
_NOTE_OF_SITE = 'former addresses'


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
        if row is None:
            return None
        try:
            answer = json.loads(row[0])
        except ValueError:
            answer = None
        return StoredAnswer(answer if isinstance(answer, dict) else None, bool(row[1]))

    def load_note_of_each_site(self) -> dict[str, dict]:
        "@return: What save_note_of_site() stored, by the address of the site. That of the last run is the last."
        with self._transaction() as cursor:
            cursor.execute(
                """SELECT site_url, answer FROM remembered_answers WHERE user_id = :user_id AND request = :request
                ORDER BY last_used, rowid;""",
                {**self._owner, 'request': _NOTE_OF_SITE},
            )
            rows = cursor.fetchall()
        notes = {}
        for site_url, text in rows:
            with contextlib.suppress(ValueError):
                note = json.loads(text)
                if isinstance(note, dict):
                    notes[site_url] = note
        return notes

    def save_note_of_site(self, note: dict) -> None:
        with self._transaction() as cursor:
            # If the clock was wrong before, the largest time is in the future. Then the new row still comes last.
            cursor.execute(
                """INSERT OR REPLACE INTO remembered_answers (site_url, user_id, module_id, request, answer,
                includes_changes_until, must_be_fetched_again, last_used)
                SELECT :site_url, :user_id, 0, :request, :note, 0, 1, MAX(:now, COALESCE(MAX(last_used), 0))
                FROM remembered_answers WHERE user_id = :user_id AND request = :request;""",
                {**self._owner, 'request': _NOTE_OF_SITE, 'note': json.dumps(note), 'now': int(time.time())},
            )

    def load_other_sites(self) -> list[str]:
        "@return: Those that have told something to a user with this id. That of the last run is the last."
        with self._transaction() as cursor:
            cursor.execute(
                """SELECT site_url FROM remembered_answers WHERE user_id = :user_id AND site_url != :site_url
                GROUP BY site_url ORDER BY MAX(last_used), MAX(rowid);""",
                self._owner,
            )
            return [site_url for (site_url,) in cursor.fetchall()]

    def copy_from_other_sites(
        self,
        sites: Collection[str],
        sites_with_newer_answers: Collection[str],
        skipped_module_ids: Collection[int],
        convert: Callable[[object], object],
    ) -> int:
        """
        Copy what a Moodle has told this user at its former addresses. If several have answered the same request, the
        answer that was used last counts, and at the same time that of the last site.
        @param sites_with_newer_answers: Those of the sites whose answers also replace older ones of this site
        @param convert: For each answer
        @return: The number of copied answers
        """
        with self._transaction() as cursor:
            own = {key: last_used for key, (*_, last_used) in self._load_rows(cursor, self._owner['site_url']).items()}
            newest = {}
            for site_url in sites:
                for key, row in self._load_rows(cursor, site_url).items():
                    last_used = row[-1]
                    is_wanted = key not in own or (site_url in sites_with_newer_answers and last_used >= own[key])
                    if is_wanted and key[0] not in skipped_module_ids:
                        newest[key] = max(row, newest.get(key, row), key=lambda row: row[-1])
            count = 0
            for (module_id, request), (text, *others) in newest.items():
                try:
                    answer = json.dumps(convert(json.loads(text)))
                except ValueError:
                    # A damaged one counts as missing.
                    continue
                cursor.execute(
                    """INSERT OR REPLACE INTO remembered_answers (site_url, user_id, module_id, request, answer,
                    includes_changes_until, must_be_fetched_again, last_used) VALUES (?, ?, ?, ?, ?, ?, ?, ?);""",
                    (*self._owner.values(), module_id, request, answer, *others),
                )
                count += 1
        return count

    def _load_rows(self, cursor: Cursor, site_url: str) -> dict[tuple[int, str], tuple]:
        """
        @return: By the course module id and the request, the answer, until when it includes changes, whether it must be
            fetched again, and when it was used last. Without the note of the site
        """
        cursor.execute(
            """SELECT module_id, request, answer, includes_changes_until, must_be_fetched_again, last_used
            FROM remembered_answers WHERE site_url = :site_url AND user_id = :user_id AND request != :note;""",
            {**self._owner, 'site_url': site_url, 'note': _NOTE_OF_SITE},
        )
        return {(module_id, request): tuple(row) for module_id, request, *row in cursor.fetchall()}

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
        "Delete old answers of all users and sites."
        with self._transaction() as cursor:
            cursor.execute(
                'DELETE FROM remembered_answers WHERE last_used < ?;', (int(time.time()) - days * SECONDS_PER_DAY,)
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
