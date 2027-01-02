"""
Remembers the answers of web service functions that log a view, so that they are only called after a change, and notes
about other activities.
"""

import asyncio
import contextlib
import json
import logging
import sqlite3
import time
from collections.abc import AsyncIterator, Callable, Collection, Mapping
from typing import NamedTuple

from moodle_dl.answer_store import AnswerStore
from moodle_dl.censoring import censor_nested, censor_registered
from moodle_dl.http_connections import gather_or_cancel
from moodle_dl.moodle.activity_updates import fetch_activity_updates
from moodle_dl.moodle.request_helper import (
    CALL_TIMEOUT_SECONDS,
    RequestHelper,
    RequestRejectedError,
)

# If the server does not send its time, the local clock counts, which can be wrong.
MARGIN_FOR_LOCAL_CLOCK_SECONDS = 24 * 60 * 60
# Long enough for an activity that a teacher hides until the next semester. A new call for it would log a view.
DAYS_TO_KEEP_UNUSED_ANSWERS = 365
# Less than what a window that closes waits for its workers
SECONDS_FOR_AN_ANSWER_AFTER_A_STOP = 3
# In the place of a course module id. Moodle counts them from 1.
NO_ACTIVITY = 0


class ActivityNotReadError(Exception):
    """There is neither a new nor a remembered answer. The files of the activity must not count as deleted."""

    def __init__(self, message: str, error_code: str = ''):
        "@param error_code: The error code with which Moodle rejected the call, empty for other reasons"
        super().__init__(message)
        self.error_code = error_code


class Reading(NamedTuple):
    selection: dict
    # False if the activity may have changed since, but Moodle refused a new answer.
    is_up_to_date: bool


class RememberedAnswers:
    """
    In each sync, first call fetch_changes(), which finds the answers that a change made outdated. Then fetch() calls
    Moodle only for answers that are missing or outdated. finish_sync() ends the sync. load_note() and save_note()
    do not depend on fetch_changes().
    """

    def __init__(self, client: RequestHelper, moodle_version: int, store: AnswerStore):
        self.client = client
        self.moodle_version = moodle_version
        self.store = store
        self._store_for_all_users = store.for_all_users()
        self._store_lock = asyncio.Lock()
        self._used_answers: set[tuple[int, str]] = set()
        self._activities_with_refused_calls: set[str] = set()
        self._open_requests: dict[asyncio.Future[Reading], asyncio.Event] = {}

    async def fetch_changes(
        self, module_ids_of_courses: Mapping[int, Collection[int]], relevant_areas: Collection[str]
    ) -> None:
        """
        Ask Moodle which activities changed since their answers were given.
        @param module_ids_of_courses: The course module ids of the activities, by course id
        @param relevant_areas: The names of the areas that can change the answers, see ActivityUpdates
        """
        try:
            times = await self._run_in_store(self.store.load_times)
        except sqlite3.Error as err:
            logging.warning('Changes of activities are not checked in this run: %s', err)
            return
        checks = []
        for course_id, module_ids in module_ids_of_courses.items():
            since_of_activity = {module_id: times[module_id] for module_id in module_ids if module_id in times}
            if since_of_activity:
                checks.append(self._fetch_changes_of_course(course_id, since_of_activity, relevant_areas))
        await gather_or_cancel(*checks)

    async def _fetch_changes_of_course(
        self, course_id: int, since_of_activity: Mapping[int, int], relevant_areas: Collection[str]
    ) -> None:
        updates = await fetch_activity_updates(self.client, self.moodle_version, course_id, since_of_activity)
        changed = [
            module_id for module_id, areas in updates.changed_areas.items() if areas.intersection(relevant_areas)
        ]
        try:
            await self._run_in_store(self.store.mark_to_be_fetched_again, changed)
        except sqlite3.Error as err:
            # The next run finds the same changes again, because the times did not move.
            logging.warning('Changes of activities in course %d are read in a later run: %s', course_id, err)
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
        activity_name: str,
        function: str,
        data: Mapping[str, object],
        select: Callable[[dict], dict],
        can_change_unreported: Callable[[dict], bool] = lambda _selection: False,
        only_remembered: bool = False,
    ) -> Reading:
        """
        @param module_id: The course module id of the activity
        @param select: Picks what is needed from an answer, and only that is stored. It must return its own result
            unchanged. An answer that was stored with another selection is fetched again.
        @param can_change_unreported: Whether an answer has to be fetched again on the next sync, although Moodle
            reports no change. Only allowed for answers whose call logs no view.
        @param only_remembered: Never call Moodle, also if the answer is missing or outdated
        @return: The selection from the remembered answer if that is up to date or if the call fails,
            otherwise from a new one
        @raise ConnectionError: Moodle does not answer, and there is no remembered answer
        @raise ActivityNotReadError: Moodle rejects the call or sends a damaged answer, and there is no remembered one
        """
        request = json.dumps([function, data], sort_keys=True)
        try:
            stored = await self._run_in_store(self.store.load, module_id, request)
        except sqlite3.Error as err:
            # A new call could log a view of something that is known.
            raise ActivityNotReadError(f'The last answer can not be loaded: {err}') from err
        remembered = stored.answer if stored is not None and _is_selection(stored.answer, select) else None
        self._used_answers.add((module_id, request))
        if remembered is not None and not stored.must_be_fetched_again:
            return Reading(remembered, is_up_to_date=True)
        if only_remembered:
            if remembered is None:
                raise ActivityNotReadError('There is no remembered answer')
            return Reading(remembered, is_up_to_date=False)

        is_sent = asyncio.Event()
        asking = asyncio.ensure_future(
            self._ask_and_remember(
                module_id, activity_name, function, data, request, select, can_change_unreported, remembered, is_sent
            )
        )
        self._open_requests[asking] = is_sent
        # A stop ends only this wait, see finishing_sent_requests().
        await asyncio.wait({asking})
        del self._open_requests[asking]
        return asking.result()

    @contextlib.asynccontextmanager
    async def finishing_sent_requests(self) -> AsyncIterator[None]:
        """
        If the block ends early, by a stop or an error, the answers of requests that Moodle has already got are still
        remembered. Otherwise the next sync would ask once more, and teachers would see a second view.
        """
        try:
            yield
        finally:
            for asking, is_sent in self._open_requests.items():
                if not is_sent.is_set():
                    asking.cancel()
            if self._open_requests:
                _, unanswered = await asyncio.wait(self._open_requests, timeout=SECONDS_FOR_AN_ANSWER_AFTER_A_STOP)
                for asking in unanswered:
                    asking.cancel()
                await asyncio.gather(*self._open_requests, return_exceptions=True)

    async def _ask_and_remember(
        self,
        module_id: int,
        activity_name: str,
        function: str,
        data: Mapping[str, object],
        request: str,
        select: Callable[[dict], dict],
        can_change_unreported: Callable[[dict], bool],
        remembered: dict | None,
        is_sent: asyncio.Event,
    ) -> Reading:
        try:
            answer, server_time = await self.client.async_post_with_server_time(
                function, dict(data), on_start=is_sent.set
            )
            if not isinstance(answer, dict):
                raise RequestRejectedError(f'Moodle answered {function} with something else than an object.')
            # Moodle should send no token, but what is stored here can be shared with others.
            selection = select(censor_nested(answer, censor_registered))
        except (RequestRejectedError, ConnectionError) as err:
            if remembered is None:
                if isinstance(err, ConnectionError):
                    raise
                raise ActivityNotReadError(str(err), err.error_code) from err
            logging.debug('The last answer of %s for activity %d is used again: %s', function, module_id, err)
            self._activities_with_refused_calls.add(str(activity_name))
            return Reading(remembered, is_up_to_date=False)

        try:
            await self._run_in_store(
                self.store.save,
                module_id,
                request,
                selection,
                includes_changes_until(server_time),
                can_change_unreported(selection),
            )
        except sqlite3.Error as err:
            logging.warning('An answer for "%s" is not remembered and is fetched again: %s', activity_name, err)
        return Reading(selection, is_up_to_date=True)

    async def load_note(self, module_id: int, name: str) -> dict | None:
        "@return: What save_note() stored under this name, empty if there is nothing, None if it can not be loaded"
        self._used_answers.add((module_id, name))
        try:
            stored = await self._run_in_store(self.store.load, module_id, name)
        except sqlite3.Error as err:
            logging.warning('What is known about activity %d can not be loaded: %s', module_id, err)
            return None
        if stored is not None and stored.answer is None:
            logging.warning(
                'What is known about activity %d is damaged. If something is missing later, a full sync finds it.',
                module_id,
            )
        return (stored.answer if stored is not None else None) or {}

    async def save_note(self, module_id: int, name: str, note: dict) -> bool:
        """
        Store what answers of Moodle told about an activity. Do not call it if load_note() returned None, because it
        replaces what is stored. A note can get lost, so a full sync must find everything without it.
        @return: Whether it is stored
        """
        self._used_answers.add((module_id, name))
        return await self._save_note(self.store, module_id, name, note, f'What is known about activity {module_id}')

    async def _save_note(
        self, store: AnswerStore, module_id: int, name: str, note: dict, description_for_log: str
    ) -> bool:
        try:
            # The last argument keeps notes out of AnswerStore.load_times(), so changes are not asked for them.
            await self._run_in_store(store.save, module_id, name, note, 0, True)
        except sqlite3.Error as err:
            logging.warning('%s can not be stored: %s', description_for_log, err)
            return False
        return True

    async def load_note_of_archive(self, name: str) -> dict | None:
        """
        A note that belongs to what is saved, whoever saved it. It is kept as long as the archive.
        @return: Empty if nothing is stored, None if it can not be loaded
        """
        try:
            stored = await self._run_in_store(self._store_for_all_users.load, NO_ACTIVITY, name)
        except sqlite3.Error as err:
            logging.warning('The note %r of the archive can not be loaded: %s', name, err)
            return None
        if stored is not None and stored.answer is None:
            logging.warning(
                'The note %r of the archive is damaged. If something is missing later, a full sync finds it.', name
            )
            # Otherwise the warning would come in each run, also after the full sync.
            await self.save_note_of_archive(name, {})
        return (stored.answer if stored is not None else None) or {}

    async def save_note_of_archive(self, name: str, note: dict) -> bool:
        "Like save_note(), see load_note_of_archive()"
        return await self._save_note(
            self._store_for_all_users, NO_ACTIVITY, name, note, f'The note {name!r} of the archive'
        )

    async def finish_sync(self) -> None:
        if self._activities_with_refused_calls:
            logging.info(
                'Moodle did not send the current state of these activities, so the last known one is kept: %s',
                ', '.join(sorted(self._activities_with_refused_calls)),
            )
        try:
            await self._run_in_store(self.store.mark_as_used, self._used_answers)
            await self._run_in_store(self.store.delete_unused_for, DAYS_TO_KEEP_UNUSED_ANSWERS)
        except sqlite3.Error as err:
            logging.warning('Old answers of Moodle could not be removed from the database: %s', err)

    async def _run_in_store(self, method: Callable, *args):
        # One after the other, because parallel writes would wait for the lock of the database until they time out.
        async with self._store_lock:
            return await asyncio.to_thread(method, *args)


def _is_selection(answer: dict | None, select: Callable[[dict], dict]) -> bool:
    try:
        return answer is not None and select(answer) == answer
    except RequestRejectedError:
        return False


def includes_changes_until(server_time: int | None) -> int:
    # Moodle can work on an answer until the call times out. A change during that time may be missing in it.
    if server_time is not None:
        return server_time - CALL_TIMEOUT_SECONDS
    return int(time.time()) - MARGIN_FOR_LOCAL_CLOCK_SECONDS
