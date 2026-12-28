import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import Callable
from typing import ClassVar

from PySide6.QtCore import QThread, Signal

from moodle_dl.config import ConfigHelper
from moodle_dl.core.courses import fetch_courses, fetch_sections
from moodle_dl.core.login import NoTokenInAnswerError, log_in_with_password, log_in_with_sso_answer
from moodle_dl.core.run_control import RunControl, RunStoppedError
from moodle_dl.core.run_lock import RunLockedError, run_lock, wait_for_the_end_of_other_runs
from moodle_dl.core.session import Session
from moodle_dl.core.sync import OutdatedPlanError, SyncPlan, download, plan_sync, send_news
from moodle_dl.database import StateRecorder
from moodle_dl.error_text import describe_error, describe_error_with_type, describe_traceback
from moodle_dl.failures import LoginFailureKind, classify_failed_login
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.types import MoodleDlOpts


class AsyncWorker(QThread):
    """Base class for workers that run asyncio coroutines in a dedicated thread."""

    error_occurred = Signal(str)

    # Qt aborts the process when a QThread is destroyed while it runs, so its owner must not hold the only reference.
    _running: ClassVar[set['AsyncWorker']] = set()

    def __init__(self) -> None:
        super().__init__()
        self._cancel_work: Callable[[], None] | None = None
        self.finished.connect(self._on_finished)

    def start(self) -> None:
        self._running.add(self)
        # Otherwise the garbage collector destroys the object, perhaps in another thread, which can crash the process.
        # Not in __init__(): Qt calls in the order of the connections, and WorkerSlot must hear of the end before.
        self.finished.connect(self.deleteLater)
        super().start()

    def _on_finished(self) -> None:
        self._running.discard(self)

    @classmethod
    def wait_for_running(cls, timeout_seconds: float) -> bool:
        "@return: False if a worker still runs after the timeout."
        deadline = time.monotonic() + timeout_seconds
        for worker in list(cls._running):
            if worker.wait(max(0, int((deadline - time.monotonic()) * 1000))):
                cls._running.discard(worker)
        return not cls._running

    @classmethod
    def silence_running(cls) -> None:
        "The window is about to close, so nobody must react to a result with a message box or a new worker."
        for worker in cls._running:
            worker.blockSignals(True)

    @classmethod
    def cancel_running(cls) -> None:
        "Has no effect on a worker that waits in blocking code."
        for worker in list(cls._running):
            if worker._cancel_work is not None:
                worker._cancel_work()

    async def _do_cancellable_work(self) -> None:
        loop = asyncio.get_running_loop()
        work = asyncio.current_task()

        def cancel() -> None:
            # The loop is closed when the work has just ended.
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(work.cancel)

        self._cancel_work = cancel
        await self.do_work()

    def run(self) -> None:
        try:
            # At its end it also cancels the tasks that do_work() has started, and waits for them.
            asyncio.run(self._do_cancellable_work())
        except asyncio.CancelledError:
            logging.debug('%s was cancelled', type(self).__name__)
            # Without any answer, the page would wait forever.
            self.error_occurred.emit(self.tr('The work was stopped before it was done.'))
        except Exception as e:
            logging.error('Worker error (%s): %s', type(e).__name__, describe_error(e))
            logging.debug(describe_traceback(e))
            self.error_occurred.emit(describe_error(e))

    async def do_work(self) -> None:
        raise NotImplementedError


class LoginWorker(AsyncWorker):
    """Performs username/password login to obtain a Moodle token."""

    login_successful = Signal()
    login_rejected = Signal()
    connection_failed = Signal(str)
    apps_refused = Signal(str)
    moodle_has_problem = Signal(str)
    login_failed = Signal(str)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, moodle_url, username: str, password: str) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self.moodle_url = moodle_url
        self.username = username
        self.password = password

    async def do_work(self) -> None:
        try:
            log_in_with_password(Session(self.opts, self.config), self.moodle_url, self.username, self.password)
            self.login_successful.emit()
        except Exception as e:
            self._report(e)

    def _report(self, error: Exception) -> None:
        kind = classify_failed_login(error)
        if kind is LoginFailureKind.WRONG_PASSWORD:
            self.login_rejected.emit()
        elif kind is LoginFailureKind.CONNECTION:
            self.connection_failed.emit(describe_error(error))
        elif kind is LoginFailureKind.APP_ACCESS:
            self.apps_refused.emit(describe_error(error))
        elif kind is LoginFailureKind.MOODLE_PROBLEM:
            self.moodle_has_problem.emit(describe_error(error))
        elif isinstance(error, (RequestRejectedError, RuntimeError, ValueError)):
            self.login_failed.emit(describe_error(error))
        else:
            self.login_failed.emit(describe_error_with_type(error))


class SSOTokenWorker(AsyncWorker):
    """Extracts and saves token from SSO callback URL."""

    login_successful = Signal()
    login_failed = Signal(str)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, moodle_url, callback_url: str) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self.moodle_url = moodle_url
        self.callback_url = callback_url

    async def do_work(self) -> None:
        try:
            log_in_with_sso_answer(Session(self.opts, self.config), self.moodle_url, self.callback_url)
            self.login_successful.emit()
        except NoTokenInAnswerError:
            self.login_failed.emit(self.tr('Could not extract token from SSO response.'))
        except (RuntimeError, ValueError) as e:
            self.login_failed.emit(describe_error(e))
        except Exception as e:
            self.login_failed.emit(describe_error_with_type(e))


class FetchCoursesWorker(AsyncWorker):
    """Fetches the list of courses available to the user."""

    courses_fetched = Signal(list)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts

    async def do_work(self) -> None:
        try:
            courses = fetch_courses(Session(self.opts, self.config))
            self.courses_fetched.emit([{'id': course.id, 'fullname': course.fullname} for course in courses])
        except (ConnectionError, ValueError, RuntimeError) as e:
            self.error_occurred.emit(describe_error(e))
        except Exception as e:
            self.error_occurred.emit(describe_error_with_type(e))


def file_to_delete(error: RunLockedError) -> str:
    "After a crash. Empty if the lock ends by itself, as on nearly every drive."
    return str(error.path) if error.only_the_file_counts else ''


class FetchWorker(AsyncWorker):
    """Fetches current Moodle state and emits changed courses for preview."""

    fetch_finished = Signal(list, object)  # emits (changed_courses, plan)
    # Another run works with the folder, so nothing was done. Emits file_to_delete().
    folder_is_busy = Signal(str)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self.control = RunControl()

    async def do_work(self) -> None:
        session = Session(self.opts, self.config)
        try:
            with run_lock(session):
                logging.info('Checking for changes...')
                plan = await plan_sync(session, self.control, keep_always_skipped=True)
        except RunLockedError as e:
            self.folder_is_busy.emit(file_to_delete(e))
        except RunStoppedError:
            logging.debug('The scan was stopped')
        else:
            # Without the lock, because the user can start the download at once.
            self.fetch_finished.emit(plan.courses, plan)


class DownloadWorker(AsyncWorker):
    """
    Downloads what the user has not skipped, and sends the notifications. Both under one lock, otherwise another run
    could begin between them.
    """

    download_started = Signal(object)  # emits the DownloadService instance
    download_finished = Signal(list)  # emits list of failed task descriptions
    # Also if they could not be sent
    notify_finished = Signal()
    # In both cases nothing was done. The first one emits file_to_delete().
    folder_is_busy = Signal(str)
    plan_outdated = Signal()

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, plan: SyncPlan) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self.plan = plan
        self.control = RunControl(on_phase=lambda _phase: self.download_started.emit(self.control.download))
        self._was_left = False

    async def do_work(self) -> None:
        session = Session(self.opts, self.config)
        try:
            with run_lock(session):
                failed_tasks = await download(session, self.plan, self.control)
                self.download_finished.emit(
                    [f'{task.file.content_filename}: {task.status.get_error_text()}' for task in failed_tasks]
                )
                if not self._was_left:
                    self._send_news(failed_tasks)
        except RunLockedError as e:
            self.folder_is_busy.emit(file_to_delete(e))
        except OutdatedPlanError:
            self.plan_outdated.emit()
        except (ConnectionError, ValueError, RuntimeError) as e:
            self.error_occurred.emit(describe_error(e))
        except Exception as e:
            self.error_occurred.emit(describe_error_with_type(e))
        else:
            self.notify_finished.emit()

    def _send_news(self, failed_tasks: list) -> None:
        from moodle_dl.notifications import get_all_notify_services

        try:
            send_news(get_all_notify_services(self.config), self.plan.database, failed_tasks)
        except Exception as e:
            # The page has shown the result of the download already.
            logging.error('The notifications could not be sent: %s', describe_error_with_type(e))
            logging.debug(describe_traceback(e))

    def request_cancel(self) -> None:
        """Request cancellation of all downloads. The user hears about what has arrived."""
        self.control.request_stop()

    def leave(self) -> None:
        "The window closes or the user logs out. The next run sends the notifications."
        self._was_left = True
        self.control.request_stop()


class WaitWorker(AsyncWorker):
    """Ends when no other run uses the folder any more."""

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    async def do_work(self) -> None:
        wait_for_the_end_of_other_runs(Session(self.opts, self.config), self._stop)


class TestMessageWorker(AsyncWorker):
    """Sends a test message with settings that may not be saved yet."""

    test_successful = Signal()
    test_failed = Signal(str)

    def __init__(self, config: ConfigHelper, channel: str, settings: dict) -> None:
        super().__init__()
        self.config = config
        self.channel = channel
        self.settings = settings

    async def do_work(self) -> None:
        try:
            from moodle_dl.notifications import send_test_message

            send_test_message(self.config, self.channel, self.settings)
            self.test_successful.emit()
        except Exception as e:
            self.test_failed.emit(describe_error(e))


class FetchSectionsWorker(AsyncWorker):
    """Fetches available sections for a course."""

    sections_fetched = Signal(list)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, course_id: int) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self.course_id = course_id

    async def do_work(self) -> None:
        self.sections_fetched.emit(fetch_sections(Session(self.opts, self.config), self.course_id))


class FetchStoredFilesWorker(AsyncWorker):
    """Fetches stored files from the database, filtering to missing ones."""

    files_fetched = Signal(list)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts

    async def do_work(self) -> None:
        import os

        database = StateRecorder(self.config, self.opts)
        courses = database.get_stored_files()
        # Filter to files that no longer exist on disk
        for course in courses:
            course.files = [f for f in course.files if not os.path.exists(f.saved_to)]
        courses = [c for c in courses if c.files]
        self.files_fetched.emit(courses)


class FetchOldFilesWorker(AsyncWorker):
    """Fetches old (superseded) file copies from the database."""

    files_fetched = Signal(list)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts

    async def do_work(self) -> None:
        database = StateRecorder(self.config, self.opts)
        courses = database.get_old_files()
        self.files_fetched.emit(courses)
