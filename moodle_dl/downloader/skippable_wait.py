import asyncio
import contextlib
from collections.abc import Awaitable
from typing import TypeVar

from moodle_dl.types import DownloadSkippedError, TaskStatus

T = TypeVar('T')


class SkippableWait:
    "Lets one download wait for something until the user skips it, also if nothing ever arrives."

    def __init__(self, status: TaskStatus):
        self._status = status
        self._loop: asyncio.AbstractEventLoop | None = None
        self._limit: asyncio.Timeout | None = None

    def request_skip(self) -> None:
        "From any thread"
        self._status.skip_requested = True
        if self._loop is not None:
            # The loop is closed when the run has just ended.
            with contextlib.suppress(RuntimeError):
                self._loop.call_soon_threadsafe(self._end_wait)

    async def wait_for(self, waiting: Awaitable[T]) -> T:
        """
        Not for work in a thread or with a file, because that would go on alone.
        @raise DownloadSkippedError: Only if it has to wait. A result that is already there is returned, so whoever goes
        on with it looks at the wish himself
        """
        # Set before the wish is looked at, so that none gets lost between the two.
        self._loop = asyncio.get_running_loop()
        limit = asyncio.timeout(None)
        try:
            async with limit:
                self._limit = limit
                if self._status.skip_requested:
                    self._end_wait()
                return await waiting
        except TimeoutError:
            if limit.expired():
                raise DownloadSkippedError from None
            raise
        finally:
            self._limit = None

    def _end_wait(self) -> None:
        if self._limit is not None:
            self._limit.reschedule(self._loop.time())
            # It can be set only once.
            self._limit = None
