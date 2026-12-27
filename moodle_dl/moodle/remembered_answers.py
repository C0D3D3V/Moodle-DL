"""Remembers the answers of web service functions that log a view, so that they are only called after a change."""

import asyncio
import json
import logging
import sqlite3
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import contextmanager

from moodle_dl.moodle.activity_updates import fetch_activity_updates
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError

# Moodle can build an answer for as long as the timeout of a request. A change during that time may be missing in it.
MAX_SECONDS_TO_BUILD_AN_ANSWER = 60


class RememberedAnswers:
    """
    The answers belong to one user of one site. First fetch_changes() marks the answers of changed activities as
    outdated, then fetch() calls Moodle only for answers that are missing or outdated.
    """

    def __init__(self, client: RequestHelper, moodle_version: int, user_id: int, db_file: str):
        self.client = client
        self.moodle_version = moodle_version
        self.db_file = db_file
        self._owner = {'site_url': client.url_base, 'user_id': user_id}
        with self._transaction() as cursor:
            # The time is in Unix seconds of the server.
            cursor.execute(
                """CREATE TABLE IF NOT EXISTS remembered_answers (
                site_url text NOT NULL,
                user_id integer NOT NULL,
                module_id integer NOT NULL,
                request text NOT NULL,
                answer text NOT NULL,
                includes_changes_until integer NOT NULL,
                is_outdated integer NOT NULL,
                PRIMARY KEY (site_url, user_id, module_id, request)
                );"""
            )

    async def fetch_changes(
        self, module_ids_of_courses: Mapping[int, Collection[int]], relevant_areas: Collection[str]
    ) -> None:
        """
        Ask Moodle which activities changed since their answers were given.
        @param module_ids_of_courses: The course module ids of the activities, by course id
        @param relevant_areas: The names of the areas that can change the answers, see ActivityUpdates
        """
        times = self._load_times()
        checks = []
        for course_id, module_ids in module_ids_of_courses.items():
            since_of_activity = {module_id: times[module_id] for module_id in module_ids if module_id in times}
            if since_of_activity:
                checks.append(self._fetch_changes_of_course(course_id, since_of_activity, relevant_areas))
        await asyncio.gather(*checks)

    async def _fetch_changes_of_course(
        self, course_id: int, since_of_activity: Mapping[int, int], relevant_areas: Collection[str]
    ) -> None:
        updates = await fetch_activity_updates(self.client, self.moodle_version, course_id, since_of_activity)
        self._mark_as_outdated(
            [module_id for module_id, areas in updates.changed_areas.items() if areas.intersection(relevant_areas)]
        )
        if updates.unknown:
            logging.info(
                'Moodle does not say whether these activities of course %d changed: %s. What was read from them before'
                ' is used again, because asking again could log a view.',
                course_id,
                ', '.join(map(str, sorted(updates.unknown))),
            )

    async def fetch(
        self,
        module_id: int,
        function: str,
        data: Mapping[str, object],
        can_change_unreported: Callable[[dict], bool] = lambda _answer: False,
    ) -> dict:
        """
        @param module_id: The course module id of the activity
        @param can_change_unreported: Whether an answer has to be fetched again on the next sync, although Moodle
            reports no change. Only allowed for answers whose call logs no view.
        @return: The remembered answer if it is up to date or if Moodle rejects the call, otherwise a new one
        @raise RequestRejectedError: Moodle rejects the call, and there is no answer to fall back on
        """
        request = json.dumps([function, data], sort_keys=True)
        remembered_answer, is_outdated = self._load(module_id, request)
        if remembered_answer is not None and not is_outdated:
            return remembered_answer
        try:
            answer, server_time = await self.client.async_post_with_server_time(function, dict(data))
            if not isinstance(answer, dict):
                raise RequestRejectedError(f'Moodle answered {function} with something else than an object.')
        except RequestRejectedError as err:
            if remembered_answer is None:
                raise
            logging.debug('The last answer of %s for activity %d is used again: %s', function, module_id, err)
            return remembered_answer
        self._save(
            module_id, request, answer, server_time - MAX_SECONDS_TO_BUILD_AN_ANSWER, can_change_unreported(answer)
        )
        return answer

    def _load_times(self) -> dict[int, int]:
        "@return: Since when a change matters, by course module id. Activities with only outdated answers are missing."
        with self._transaction() as cursor:
            cursor.execute(
                """SELECT module_id, MIN(includes_changes_until) FROM remembered_answers
                WHERE site_url = :site_url AND user_id = :user_id AND is_outdated = 0 GROUP BY module_id;""",
                self._owner,
            )
            return dict(cursor.fetchall())

    def _load(self, module_id: int, request: str) -> tuple[dict | None, bool]:
        with self._transaction() as cursor:
            cursor.execute(
                """SELECT answer, is_outdated FROM remembered_answers WHERE site_url = :site_url
                AND user_id = :user_id AND module_id = :module_id AND request = :request;""",
                {**self._owner, 'module_id': module_id, 'request': request},
            )
            row = cursor.fetchone()
        if row is None:
            return None, True
        try:
            answer = json.loads(row[0])
        except ValueError:
            answer = None
        return (answer, bool(row[1])) if isinstance(answer, dict) else (None, True)

    def _save(self, module_id: int, request: str, answer: dict, includes_changes_until: int, is_outdated: bool) -> None:
        try:
            with self._transaction() as cursor:
                cursor.execute(
                    """INSERT OR REPLACE INTO remembered_answers VALUES (:site_url, :user_id, :module_id, :request,
                    :answer, :includes_changes_until, :is_outdated);""",
                    {
                        **self._owner,
                        'module_id': module_id,
                        'request': request,
                        'answer': json.dumps(answer),
                        'includes_changes_until': includes_changes_until,
                        'is_outdated': is_outdated,
                    },
                )
        except sqlite3.Error as err:
            logging.warning('An answer of activity %d is not remembered and is fetched again: %s', module_id, err)

    def _mark_as_outdated(self, module_ids: Collection[int]) -> None:
        with self._transaction() as cursor:
            cursor.executemany(
                """UPDATE remembered_answers SET is_outdated = 1
                WHERE site_url = :site_url AND user_id = :user_id AND module_id = :module_id;""",
                [{**self._owner, 'module_id': module_id} for module_id in module_ids],
            )

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Cursor]:
        conn = sqlite3.connect(self.db_file)
        try:
            with conn:
                yield conn.cursor()
        finally:
            conn.close()
