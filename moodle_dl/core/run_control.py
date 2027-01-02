import asyncio
import contextlib
import threading
from collections.abc import Callable, Iterator
from enum import Enum, auto
from typing import TypeVar

from moodle_dl.blocking_call import wait_for_blocking_call
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.fake_download_service import FakeDownloadService

T = TypeVar('T')


class RunPhase(Enum):
    SCANNING = auto()
    DOWNLOADING = auto()
    NOTIFYING = auto()
    RUNNING_COMMAND = auto()


class RunStoppedError(Exception):
    "Somebody has stopped the run before it found out what to download. This is no failure."


class RunControl:
    "Lets other threads watch one run and stop it."

    def __init__(self, on_phase: Callable[[RunPhase], None] | None = None):
        "@param on_phase: Is called in the thread of the run at the start of each phase"
        self._on_phase = on_phase
        # Set when the phase DOWNLOADING begins. Its `status` and `all_tasks` can be read at any time.
        self.download: DownloadService | FakeDownloadService | None = None
        # Of the post_sync_command, set when the phase RUNNING_COMMAND begins
        self.command_name = ''
        self._is_stop_requested = False
        self._stop_work: Callable[[], None] | None = None

    @property
    def is_stop_requested(self) -> bool:
        return self._is_stop_requested

    def request_stop(self) -> None:
        """
        From any thread, also before the run has started. A scan ends with a RunStoppedError as soon as it waits for an
        asynchronous call. A download leaves out the files that are not complete. The command of the user is ended.
        """
        self._is_stop_requested = True
        stop_work = self._stop_work
        if stop_work is not None:
            stop_work()

    def enter(self, phase: RunPhase) -> None:
        if self._on_phase is not None:
            self._on_phase(phase)

    @contextlib.contextmanager
    def scan(self) -> Iterator[None]:
        "@raise RunStoppedError: The user has stopped the run, now or before. Then the block ends with it."
        with self._ending_after_a_stop():
            self.enter(RunPhase.SCANNING)
            yield

    async def ask(self, question: Callable[[], T]) -> T:
        """
        For a blocking request between two phases. It must change nothing, see wait_for_blocking_call().
        @raise RunStoppedError: The user has stopped the run, now or before.
        """

        async def wait_for_answer() -> T:
            with self._ending_after_a_stop():
                return await wait_for_blocking_call(question)

        # A task of its own, because a late stop can still cancel it.
        return await asyncio.create_task(wait_for_answer())

    @contextlib.contextmanager
    def _ending_after_a_stop(self) -> Iterator[None]:
        """
        After a stop, the block ends with a RunStoppedError, whatever else happened in it. The task has to end after it,
        because a late stop can still cancel the task.
        """
        loop, task = asyncio.get_running_loop(), asyncio.current_task()
        is_cancelled = False

        def cancel() -> None:
            nonlocal is_cancelled
            # The user can press the button twice.
            if not is_cancelled:
                is_cancelled = True
                task.cancel()

        def stop() -> None:
            # The loop is closed when the run has just ended.
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(cancel)

        # Set before the wish is looked at, so that none gets lost between the two. The same in start_download().
        self._stop_work = stop
        try:
            self._raise_if_stopped()
            yield
            self._raise_if_stopped()
        except (Exception, asyncio.CancelledError) as error:
            # Ctrl+C and the exit of the window cancel the task too.
            is_cancelled_by_others = task.cancelling() > int(is_cancelled)
            if not self._is_stop_requested or is_cancelled_by_others or isinstance(error, RunStoppedError):
                raise
            raise RunStoppedError from error
        finally:
            self._stop_work = None

    def _raise_if_stopped(self) -> None:
        if self._is_stop_requested:
            raise RunStoppedError

    def start_download(self, download: DownloadService | FakeDownloadService) -> None:
        self.download = download
        self._stop_work = download.request_stop
        # The wish can be older than the download.
        if self._is_stop_requested:
            download.request_stop()
        self.enter(RunPhase.DOWNLOADING)

    def start_command(self, name: str) -> Callable[[], bool]:
        "@return: Tells whether somebody has asked for a stop since now. A stop of the download does not count."
        stop = threading.Event()
        self._stop_work = stop.set
        self.command_name = name
        self.enter(RunPhase.RUNNING_COMMAND)
        return stop.is_set
