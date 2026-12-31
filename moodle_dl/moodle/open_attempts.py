"""
Reads quiz attempts that are still open. Only for the option download_open_quiz_attempts.

If the time of an attempt is over, mod_quiz_get_attempt_summary hands it in in the name of the student
(quiz_attempt::handle_if_time_expired() in Moodle). mod_quiz_get_attempt_access_information, which tells the end, does
the same. So the end is computed from the two lists, which change nothing, and they are read right before each call.
"""

import time

from moodle_dl.moodle.answer_fields import get_objects
from moodle_dl.moodle.quiz_list import LIST_FUNCTION
from moodle_dl.moodle.request_helper import RequestHelper

SUMMARY_FUNCTION = 'mod_quiz_get_attempt_summary'

_SECONDS_BEFORE_THE_END = 600
# Together with the time limit of the call, this must stay far below _SECONDS_BEFORE_THE_END.
_LONGEST_WAIT_SECONDS = 60
_MOST_LOOKS = 3


class AttemptNotReadError(Exception):
    """The open attempt is not read in this run. Nothing is known about its content."""


class _LookIsTooOldError(Exception):
    pass


def find_reason_against_reading(quiz: dict, attempt: dict, server_time: int | None) -> str | None:
    """
    All checks that an open attempt has to pass right before it is read.
    @param quiz: Its entry in the list of quizzes, which includes the extra time of the student
    @param attempt: Its entry in the list of attempts
    @param server_time: When the server sent the entries (Unix seconds of its own clock)
    @return: None if it can be read
    """
    if attempt.get('state') != 'inprogress':
        return 'it is not in progress'
    if quiz.get('hasquestions') != 1:
        return 'Moodle does not let the student into the quiz'
    if server_time is None:
        return 'the server does not say its time'

    start, time_limit, closing_time = attempt.get('timestart'), quiz.get('timelimit'), quiz.get('timeclose')
    if not all(type(value) is int and value >= 0 for value in (start, time_limit, closing_time)) or start == 0:
        return 'a time is missing or odd'
    end = min([start + time_limit] * (time_limit > 0) + [closing_time] * (closing_time > 0), default=None)
    # Moodle does not update this field when an exception is deleted. The call would, and then Moodle ends the attempt
    # earlier. A plugin with an end of its own also makes a difference here.
    if 'timecheckstate' not in attempt or attempt['timecheckstate'] != end:
        return 'Moodle names different ends'
    # Without an end, Moodle has no reason to hand the attempt in.
    if end is not None and end <= server_time + _SECONDS_BEFORE_THE_END:
        return 'its time is over or nearly over'
    return None


class OpenAttemptReader:
    def __init__(self, client: RequestHelper, user_id: int, list_function: str):
        "@param list_function: The function of this Moodle that lists attempts"
        self.client = client
        self.user_id = user_id
        self.list_function = list_function

    async def fetch(self, course_id: int, quiz_id: int, attempt_id: int) -> dict:
        """
        @param course_id: A course in which the student may open every quiz. Otherwise Moodle can log a refused access.
        @return: The answer with the questions
        @raise AttemptNotReadError: The attempt could change, or it did not answer
        """
        for _ in range(_MOST_LOOKS):
            quiz, attempt, server_time = await self._look_at(course_id, quiz_id, attempt_id)
            if reason := find_reason_against_reading(quiz, attempt, server_time):
                raise AttemptNotReadError(reason)
            try:
                answer, _ = await self.client.async_post_with_server_time(
                    SUMMARY_FUNCTION,
                    {'attemptid': attempt_id},
                    on_start=_WaitingTime().check,
                    # A repetition would be a call without a look.
                    max_tries=1,
                )
                return answer
            except _LookIsTooOldError:
                continue
            except ConnectionError as error:
                raise AttemptNotReadError(str(error)) from None
        raise AttemptNotReadError('too many other requests came first')

    async def _look_at(self, course_id: int, quiz_id: int, attempt_id: int) -> tuple[dict, dict, int | None]:
        quizzes = await self.client.async_post(LIST_FUNCTION, {'courseids': {'0': course_id}})
        attempts, server_time = await self.client.async_post_with_server_time(
            self.list_function, {'quizid': quiz_id, 'userid': self.user_id, 'status': 'all'}
        )
        return (
            _find_only_entry(quizzes, 'quizzes', quiz_id),
            _find_only_entry(attempts, 'attempts', attempt_id),
            server_time,
        )


class _WaitingTime:
    "Only a duration is measured, because the clock of the computer can be wrong."

    def __init__(self):
        self._starts = self._read_clocks()

    @staticmethod
    def _read_clocks() -> tuple[float, float]:
        # On Linux and macOS, the first one stands still while the computer sleeps.
        return time.monotonic(), time.time()

    def check(self) -> None:
        durations = [now - start for start, now in zip(self._starts, self._read_clocks(), strict=True)]
        if not all(0 <= duration <= _LONGEST_WAIT_SECONDS for duration in durations):
            raise _LookIsTooOldError()


def _find_only_entry(answer: object, key: str, entry_id: int) -> dict:
    "@return: Empty if it is missing or not unique"
    entries = get_objects(answer, key) if isinstance(answer, dict) else []
    found = [entry for entry in entries if entry.get('id') == entry_id]
    return found[0] if len(found) == 1 else {}
