"""Waits when a chat takes no more messages at the moment, because complete lists can need many of them."""

import logging
import math
import time
from collections.abc import Callable
from http import HTTPStatus

from requests import Response

MAX_TRIES = 3
# Telegram takes about 20 messages a minute in a group.
MAX_SECONDS_TO_WAIT = 60
MAX_SECONDS_TO_WAIT_IN_ALL = 600
_SECONDS_IF_NOT_TOLD = 5


class TooManyMessagesError(ConnectionError):
    "The chat takes no more messages at the moment, so it is useless to try the next one."


class PatientSender:
    "One for each chat and run, because all its messages together may only wait for a limited time"

    def __init__(self):
        self._seconds_waited = 0.0

    def send(self, send: Callable[[], Response]) -> Response:
        "Raise TooManyMessagesError if the chat still takes no message after some tries, or wants a longer break."
        for tries_left in reversed(range(MAX_TRIES)):
            response = send()
            if response.status_code != HTTPStatus.TOO_MANY_REQUESTS:
                return response
            seconds = _seconds_to_wait(response)
            is_too_long = seconds > MAX_SECONDS_TO_WAIT or self._seconds_waited + seconds > MAX_SECONDS_TO_WAIT_IN_ALL
            if not tries_left or is_too_long:
                break
            logging.debug('Too many messages, the next one is sent in %s seconds.', seconds)
            self._seconds_waited += seconds
            time.sleep(seconds)
        raise TooManyMessagesError(f'Too many messages were sent. The next one is possible in {seconds:.0f} seconds')


def _seconds_to_wait(response: Response) -> float:
    try:
        # Telegram writes it only into the answer.
        wanted = response.headers.get('Retry-After') or response.json()['parameters']['retry_after']
        seconds = float(wanted)
    except (KeyError, TypeError, ValueError, OverflowError):
        return _SECONDS_IF_NOT_TOLD
    return max(seconds, 0) if math.isfinite(seconds) else _SECONDS_IF_NOT_TOLD
