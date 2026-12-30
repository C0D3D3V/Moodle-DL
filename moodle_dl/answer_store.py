"""Stores answers of Moodle in the state database, for moodle_dl.moodle.remembered_answers."""

import json
import re
import sys
import time
from collections.abc import Collection
from contextlib import AbstractContextManager
from sqlite3 import Cursor
from typing import NamedTuple

from moodle_dl.sqlite_transaction import transaction

SECONDS_PER_DAY = 24 * 60 * 60


class StoredAnswer(NamedTuple):
    # None if the entry is damaged
    answer: dict | None
    must_be_fetched_again: bool


class _Entry(NamedTuple):
    site_url: str
    includes_changes_until: int
    must_be_fetched_again: bool


class AnswerStore:
    """
    The answers belong to one user of one site. A Moodle can move: what this site does not have is taken from another
    one, if user, activity and request with its instance id are the same. Every method can raise sqlite3.Error. The
    table belongs to this class and has no part in the schema version of StateRecorder. It is created on first use.
    """

    def __init__(self, db_file: str, site_url: str, user_id: int):
        self.db_file = db_file
        self._site_url = site_url
        self._owner = {'site_url': site_url, 'user_id': user_id}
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
            for site_url in self._load_sites(cursor):
                cursor.execute(
                    """SELECT answer, must_be_fetched_again FROM remembered_answers WHERE site_url = :site_url
                    AND user_id = :user_id AND module_id = :module_id AND request = :request;""",
                    {**self._owner, 'site_url': site_url, 'module_id': module_id, 'request': request},
                )
                row = cursor.fetchone()
                if row is not None:
                    break
            else:
                return None
        try:
            answer = json.loads(self._at_this_site(row[0], site_url))
        except ValueError:
            answer = None
        return StoredAnswer(answer if isinstance(answer, dict) else None, bool(row[1]))

    def load_times(self) -> dict[int, int]:
        "@return: Since when a change matters, by course module id. Answers that are fetched again anyway do not count."
        times = {}
        with self._transaction() as cursor:
            for (module_id, _request), entry in self._load_used_entries(cursor).items():
                if not entry.must_be_fetched_again:
                    times[module_id] = min(entry.includes_changes_until, times.get(module_id, sys.maxsize))
        return times

    def mark_to_be_fetched_again(self, module_ids: Collection[int]) -> None:
        with self._transaction() as cursor:
            cursor.executemany(
                """UPDATE remembered_answers SET must_be_fetched_again = 1 WHERE site_url = :site_url
                AND user_id = :user_id AND module_id = :module_id AND request = :request;""",
                [
                    {**self._owner, 'site_url': entry.site_url, 'module_id': module_id, 'request': request}
                    for (module_id, request), entry in self._load_used_entries(cursor).items()
                    if module_id in module_ids
                ],
            )

    def mark_as_used(self, answers: Collection[tuple[int, str]]) -> None:
        "@param answers: The course module id and the request of each answer"
        with self._transaction() as cursor:
            entries = self._load_used_entries(cursor)
            cursor.executemany(
                """UPDATE remembered_answers SET last_used = :now WHERE site_url = :site_url
                AND user_id = :user_id AND module_id = :module_id AND request = :request;""",
                [
                    {
                        **self._owner,
                        'site_url': entries[module_id, request].site_url,
                        'now': int(time.time()),
                        'module_id': module_id,
                        'request': request,
                    }
                    for module_id, request in answers
                    if (module_id, request) in entries
                ],
            )

    def delete_unused_for(self, days: int) -> None:
        "Delete old answers of all users and sites."
        with self._transaction() as cursor:
            cursor.execute(
                'DELETE FROM remembered_answers WHERE last_used < ?;', (int(time.time()) - days * SECONDS_PER_DAY,)
            )

    def exists(self) -> bool:
        "Whether this database has the table."
        with transaction(self.db_file) as cursor:
            cursor.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'remembered_answers';")
            return cursor.fetchone() is not None

    def _at_this_site(self, answer: str, site_url: str) -> str:
        "The files in an answer of another site are at the address of this one now."
        if site_url == self._site_url:
            return answer
        # The site can call itself with another scheme, and with or without `www.`.
        scheme, _, address = self._site_url.partition('://')
        _, _, former_address = site_url.partition('://')
        former_name = former_address.rpartition('@')[2].rstrip('/').removeprefix('www.')
        new_site = f'{scheme}://{address.rpartition("@")[2]}'.rstrip('/')
        pattern = r'https?://(?:www\.)?' + re.escape(former_name) + r'(?![\w-]|[.:]\w)'
        return re.sub(pattern, lambda _match: new_site, answer, flags=re.IGNORECASE)

    def _load_sites(self, cursor: Cursor) -> list[str]:
        "@return: This one first, then the others with answers for the same user, the last used one first"
        if self._sites is None:
            cursor.execute(
                """SELECT site_url FROM remembered_answers WHERE user_id = :user_id AND site_url != :site_url
                GROUP BY site_url ORDER BY MAX(last_used) DESC;""",
                self._owner,
            )
            self._sites = [self._site_url, *(site_url for (site_url,) in cursor.fetchall())]
        return self._sites

    def _load_used_entries(self, cursor: Cursor) -> dict[tuple[int, str], _Entry]:
        "@return: For each course module id and request the entry that load() finds"
        entries: dict[tuple[int, str], _Entry] = {}
        for site_url in self._load_sites(cursor):
            cursor.execute(
                """SELECT module_id, request, includes_changes_until, must_be_fetched_again FROM remembered_answers
                WHERE site_url = :site_url AND user_id = :user_id;""",
                {**self._owner, 'site_url': site_url},
            )
            for module_id, request, includes_changes_until, must_be_fetched_again in cursor.fetchall():
                entry = _Entry(site_url, includes_changes_until, bool(must_be_fetched_again))
                entries.setdefault((module_id, request), entry)
        return entries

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
