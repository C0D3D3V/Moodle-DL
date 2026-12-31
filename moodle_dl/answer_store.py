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
LARGEST_NUMBER_IN_DATABASE = 2**63 - 1


class StoredAnswer(NamedTuple):
    # None if the entry is damaged
    answer: dict | None
    must_be_fetched_again: bool
    # Where it comes from if that is not this address. Its files have the address of that time.
    other_site_url: str | None = None


class _Entry(NamedTuple):
    row_id: int
    site_url: str
    includes_changes_until: int
    must_be_fetched_again: bool


class AnswerStore:
    """
    The answers belong to one user of one site. Every method can raise sqlite3.Error. The table belongs to this class
    and has no part in the schema version of StateRecorder. It is created on first use.
    """

    def __init__(
        self,
        db_file: str,
        site_url: str,
        user_id: int,
        is_same_answer: Callable[[str, int, str], bool] = lambda _site_url, _module_id, _request: False,
    ):
        """
        @param is_same_answer: Whether what another site told under a course module id and a request counts here too,
            because the Moodle has moved
        """
        self.db_file = db_file
        self._site_url = site_url
        self._user_id = user_id
        self._is_same_answer = is_same_answer
        self._has_table = False
        self._sites: list[str] | None = None

    def save(
        self, module_id: int, request: str, answer: dict, includes_changes_until: int, must_be_fetched_again: bool
    ) -> None:
        "@param includes_changes_until: Unix seconds of the server"
        with self._transaction() as cursor:
            cursor.execute(
                """INSERT OR REPLACE INTO remembered_answers (site_url, user_id, module_id, request, answer,
                includes_changes_until, must_be_fetched_again, last_used)
                VALUES (:site_url, :user_id, :module_id, :request, :answer, :includes_changes_until,
                :must_be_fetched_again, :last_used);""",
                {
                    'site_url': self._site_url,
                    'user_id': self._user_id,
                    'module_id': module_id,
                    'request': request,
                    'answer': json.dumps(answer),
                    'includes_changes_until': includes_changes_until,
                    'must_be_fetched_again': must_be_fetched_again,
                    'last_used': max(int(time.time()), 1 + self._load_last_use(cursor, module_id, request)),
                },
            )

    def load(self, module_id: int, request: str, only_from_this_address: bool = False) -> StoredAnswer | None:
        with self._transaction() as cursor:
            sites = [self._site_url] if only_from_this_address else None
            entry = self._load_entries(cursor, module_id, request, sites).get((module_id, request))
            if entry is None:
                return None
            cursor.execute('SELECT answer FROM remembered_answers WHERE rowid = ?;', (entry.row_id,))
            text = cursor.fetchone()[0]
        try:
            answer = json.loads(text)
        except ValueError:
            answer = None
        return StoredAnswer(
            answer if isinstance(answer, dict) else None,
            entry.must_be_fetched_again,
            other_site_url=entry.site_url if entry.site_url != self._site_url else None,
        )

    def load_note_of_each_site(self, name: str) -> dict[str, dict]:
        "@return: What was saved under this name as the request, by the address of the site. The last used is the last."
        with self._transaction() as cursor:
            cursor.execute(
                """SELECT site_url, answer FROM remembered_answers WHERE user_id = ? AND request = ?
                ORDER BY last_used, rowid;""",
                (self._user_id, name),
            )
            rows = cursor.fetchall()
        notes = {}
        for site_url, text in rows:
            with contextlib.suppress(ValueError):
                note = json.loads(text)
                if isinstance(note, dict):
                    notes[site_url] = note
        return notes

    def load_times(self) -> dict[int, int]:
        "@return: Since when a change matters, by course module id. Answers that are fetched again anyway do not count."
        times = {}
        with self._transaction() as cursor:
            for (module_id, _), entry in self._load_entries(cursor).items():
                if not entry.must_be_fetched_again:
                    until = entry.includes_changes_until
                    times[module_id] = min(until, times.get(module_id, until))
        return times

    def mark_to_be_fetched_again(self, module_ids: Collection[int]) -> None:
        with self._transaction() as cursor:
            cursor.executemany(
                'UPDATE remembered_answers SET must_be_fetched_again = 1 WHERE rowid = ?;',
                [
                    (entry.row_id,)
                    for (module_id, _), entry in self._load_entries(cursor).items()
                    if module_id in module_ids
                ],
            )

    def mark_as_used(self, answers: Collection[tuple[int, str]]) -> None:
        "@param answers: The course module id and the request of each answer"
        with self._transaction() as cursor:
            entries = self._load_entries(cursor)
            cursor.executemany(
                'UPDATE remembered_answers SET last_used = MAX(last_used, ?) WHERE rowid = ?;',
                [(int(time.time()), entries[answer].row_id) for answer in answers if answer in entries],
            )

    def _load_entries(
        self,
        cursor: Cursor,
        module_id: int | None = None,
        request: str | None = None,
        sites: Collection[str] | None = None,
    ) -> dict[tuple[int, str], _Entry]:
        """
        @param module_id: None for all of them, like the request and the sites
        @return: By course module id and request the answer that counts. That is the one that was used or stored last,
            because a Moodle can also move back.
        """
        rows = []
        for site_url in sites or self._load_sites(cursor):
            # Without the site, the table has no index for this.
            cursor.execute(
                f"""SELECT last_used, rowid, module_id, request, includes_changes_until, must_be_fetched_again
                FROM remembered_answers WHERE site_url = :site_url AND user_id = :user_id
                {'' if module_id is None else 'AND module_id = :module_id AND request = :request'};""",
                {'site_url': site_url, 'user_id': self._user_id, 'module_id': module_id, 'request': request},
            )
            rows += [(*row, site_url) for row in cursor.fetchall()]
        return {
            (id_, name): _Entry(row_id, site_url, includes_changes_until, bool(must_be_fetched_again))
            for _, row_id, id_, name, includes_changes_until, must_be_fetched_again, site_url in sorted(rows)
            if site_url == self._site_url or self._is_same_answer(site_url, id_, name)
        }

    def _load_last_use(self, cursor: Cursor, module_id: int, request: str) -> int:
        "@return: Of the same request at any address. It is in the future if the clock was wrong then."
        times = [0]
        for site_url in self._load_sites(cursor):
            cursor.execute(
                """SELECT last_used FROM remembered_answers
                WHERE site_url = ? AND user_id = ? AND module_id = ? AND request = ?;""",
                (site_url, self._user_id, module_id, request),
            )
            times += [last_used for (last_used,) in cursor.fetchall() if isinstance(last_used, int)]
        return min(max(times), LARGEST_NUMBER_IN_DATABASE - 1)

    def _load_sites(self, cursor: Cursor) -> list[str]:
        "@return: This one, and all others that have told something to a user with this id"
        if self._sites is None:
            cursor.execute(
                'SELECT DISTINCT site_url FROM remembered_answers WHERE user_id = :user_id AND site_url != :site_url;',
                {'user_id': self._user_id, 'site_url': self._site_url},
            )
            self._sites = [self._site_url, *(site_url for (site_url,) in cursor.fetchall())]
        return self._sites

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
