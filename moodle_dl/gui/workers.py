import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from typing import ClassVar

from PySide6.QtCore import QCoreApplication, QThread, Signal

from moodle_dl.config import ConfigHelper
from moodle_dl.core.courses import fetch_courses, fetch_sections
from moodle_dl.core.login import log_in_with_password
from moodle_dl.core.session import Session
from moodle_dl.core.web_login import (
    WebAnswerError,
    WebAnswerProblem,
    WebLogin,
    log_in_with_web_answer,
    start_web_login,
)
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.error_text import describe_error, describe_error_with_type, describe_traceback
from moodle_dl.failures import LoginFailureKind, classify_failed_login
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestRejectedError, UnencryptedMoodleError
from moodle_dl.types import MoodleDlOpts, MoodleURL, TaskState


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


def explain_missing_encryption() -> str:
    return QCoreApplication.translate(
        'Login',
        'This login would go on without encryption, so others in the network could read it. If you accept that, enter'
        ' the address with http:// in front.',
    )


class _WorkerOfALogin(AsyncWorker):
    "Asks an address that is perhaps no Moodle, and tells the kinds of failures apart."

    login_rejected = Signal()
    connection_failed = Signal(str)
    apps_refused = Signal(str)
    moodle_has_problem = Signal(str)
    login_failed = Signal(str)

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
        elif isinstance(error, UnencryptedMoodleError):
            self.login_failed.emit(explain_missing_encryption())
        elif isinstance(error, (RequestRejectedError, RuntimeError, ValueError)):
            self.login_failed.emit(describe_error(error))
        else:
            self.login_failed.emit(describe_error_with_type(error))


class LoginWorker(_WorkerOfALogin):
    """Performs username/password login to obtain a Moodle token."""

    login_successful = Signal()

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


class StartWebLoginWorker(_WorkerOfALogin):
    "Prepares the login on the page of the university."

    web_login_started = Signal(object)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, moodle_url: MoodleURL) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self.moodle_url = moodle_url

    async def do_work(self) -> None:
        try:
            self.web_login_started.emit(start_web_login(Session(self.opts, self.config), self.moodle_url))
        except Exception as e:
            self._report(e)


class SSOTokenWorker(AsyncWorker):
    "Checks and saves the answer of the login on the page of the university."

    login_successful = Signal()
    login_failed = Signal(str)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, web_login: WebLogin, answer: str) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self.web_login = web_login
        self.answer = answer

    async def do_work(self) -> None:
        try:
            log_in_with_web_answer(Session(self.opts, self.config), self.web_login, self.answer)
            self.login_successful.emit()
        except WebAnswerError as e:
            if e.problem is WebAnswerProblem.OTHER_LOGIN:
                text = self.tr('The answer belongs to another login. Open the login page again.')
            else:
                text = self.tr('The answer of the Moodle is not complete. Open the login page again.')
            self.login_failed.emit(text)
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


class FetchWorker(AsyncWorker):
    """Fetches current Moodle state and emits changed courses for preview."""

    fetch_finished = Signal(list, object)  # emits (changed_courses, database)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts

    async def do_work(self) -> None:
        moodle = MoodleService(self.config, self.opts)
        database = StateRecorder(self.config, self.opts)

        logging.info('Checking for changes...')
        changed_courses = await moodle.fetch_state(database, keep_always_skipped=True)

        self.fetch_finished.emit(changed_courses, database)


class DownloadWorker(AsyncWorker):
    """Runs the download pipeline with pre-fetched courses and database."""

    download_started = Signal(object)  # emits the DownloadService instance
    download_finished = Signal(list)  # emits list of failed task descriptions
    progress_update = Signal(object)  # emits DownloadStatus

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, changed_courses: list, database: object) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self.changed_courses = changed_courses
        self.database = database
        self.download_service = None
        # Without those that the user skipped
        self.failed_tasks: list = []
        self._cancel_requested = False

    async def do_work(self) -> None:
        try:
            if self.opts.without_downloading_files:
                from moodle_dl.downloader.fake_download_service import (
                    FakeDownloadService,
                )

                self.download_service = FakeDownloadService(self.changed_courses, self.config, self.opts, self.database)
            else:
                self.download_service = DownloadService(self.changed_courses, self.config, self.opts, self.database)

            if self._cancel_requested:
                self.request_cancel()

            self.download_started.emit(self.download_service)

            await self.download_service.real_run()

            self.failed_tasks = [
                task for task in self.download_service.get_failed_tasks() if not task.status.skip_requested
            ]
            self.download_finished.emit(
                [f'{task.file.content_filename}: {task.status.get_error_text()}' for task in self.failed_tasks]
            )
        except (ConnectionError, ValueError, RuntimeError) as e:
            self.error_occurred.emit(describe_error(e))
        except Exception as e:
            self.error_occurred.emit(describe_error_with_type(e))

    def request_cancel(self) -> None:
        """Request cancellation of all downloads."""
        self._cancel_requested = True
        if self.download_service is not None:
            # Snapshot task list to avoid race with worker thread
            tasks = list(self.download_service.all_tasks)
            for task in tasks:
                if task.status.state in (TaskState.INIT, TaskState.STARTED):
                    task.status.skip_requested = True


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


class NotifyWorker(AsyncWorker):
    """Sends post-download notifications via all configured services."""

    notify_finished = Signal()

    def __init__(self, config: ConfigHelper, database: object, failed_tasks: list) -> None:
        super().__init__()
        self.config = config
        self.database = database
        self.failed_tasks = failed_tasks

    async def do_work(self) -> None:
        from moodle_dl.notifications import get_all_notify_services
        from moodle_dl.notifications.notifier import notify_about_failed_downloads, notify_about_pending_changes

        services = get_all_notify_services(self.config)
        notify_about_pending_changes(services, self.database)
        notify_about_failed_downloads(services, self.failed_tasks)
        self.notify_finished.emit()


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
