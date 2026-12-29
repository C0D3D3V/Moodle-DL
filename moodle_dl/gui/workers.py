import asyncio
import contextlib
import functools
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import ClassVar

from PySide6.QtCore import QCoreApplication, QThread, Signal

from moodle_dl.config import ConfigHelper
from moodle_dl.core.courses import fetch_courses, fetch_sections
from moodle_dl.core.errors import RequestRejectedError, UnencryptedMoodleError
from moodle_dl.core.login import (
    CheckedLogin,
    OldCookiesError,
    RefusedTokenError,
    log_in_with_password,
    save_checked_login,
    save_login,
)
from moodle_dl.core.moved_folder import MoveKind, find_move, follow
from moodle_dl.core.run_control import RunControl, RunStoppedError
from moodle_dl.core.run_lock import RunLockedError, run_lock, wait_for_the_end_of_other_runs
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import SiteCheck, SiteCheckError, SiteCheckKind, check_site
from moodle_dl.core.sync import OutdatedPlanError, SyncPlan, download, plan_sync, send_news
from moodle_dl.core.web_login import (
    WebAnswerError,
    WebLogin,
    log_in_with_web_answer,
    start_web_login,
)
from moodle_dl.error_text import describe_error, describe_error_with_type, describe_traceback
from moodle_dl.failures import LoginFailureKind, classify_failed_login
from moodle_dl.gui.browser_check import find_browser_fault
from moodle_dl.types import Course, MoodleDlOpts


class AsyncWorker(QThread):
    """Base class for workers that run asyncio coroutines in a dedicated thread."""

    error_occurred = Signal(str)

    # Qt aborts the process when a QThread is destroyed while it runs, so its owner must not hold the only reference.
    _running: ClassVar[set['AsyncWorker']] = set()
    # Until Qt has deleted the object. A caught exception keeps its frames and with them the worker, so the garbage
    # collector could otherwise destroy it in any thread, while the window thread deletes it too.
    _not_deleted: ClassVar[dict[int, 'AsyncWorker']] = {}

    def __init__(self) -> None:
        super().__init__()
        self._cancel_work: Callable[[], None] | None = None
        self.finished.connect(self._on_finished)

    def start(self) -> None:
        self._running.add(self)
        self._not_deleted[id(self)] = self
        # The slot must not hold the worker itself, otherwise it would never go away.
        self.destroyed.connect(functools.partial(self._not_deleted.pop, id(self), None))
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
                if worker.signalsBlocked():
                    # Its end was not heard, see start().
                    worker.deleteLater()
        return not cls._running

    @classmethod
    def silence_running(cls) -> None:
        "The window is about to close, so nobody must react to a result with a message box or a new worker."
        for worker in cls._running:
            worker.blockSignals(True)

    @classmethod
    def cancel_running(cls) -> None:
        for worker in list(cls._running):
            worker.cancel()

    def cancel(self) -> None:
        "Has no effect while the worker waits in blocking code."
        if self._cancel_work is not None:
            self._cancel_work()

    def leave(self) -> None:
        "Nobody waits for the result any more. A worker that has something to stop ends early, all others go on."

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
        'Moodle-DL stopped this login, because it would go on without encryption. Others in the same network could read'
        ' your password.',
    )


def explain_refused_token() -> str:
    return QCoreApplication.translate(
        'Login', 'Moodle does not accept this token. It may have expired. Log in another way to get a new one.'
    )


def explain_failed_login(error: Exception) -> str:
    if isinstance(error, UnencryptedMoodleError):
        return explain_missing_encryption()
    if isinstance(error, RefusedTokenError):
        return explain_refused_token()
    if isinstance(error, (RequestRejectedError, RuntimeError, ValueError)):
        return describe_error(error)
    return describe_error_with_type(error)


_SIGNALS_OF_A_FAILED_CHECK = {
    SiteCheckKind.NOT_REACHABLE: 'connection_failed',
    SiteCheckKind.CERTIFICATE: 'connection_failed',
    SiteCheckKind.NO_MOODLE: 'apps_refused',
    SiteCheckKind.APPS_OFF: 'apps_refused',
    SiteCheckKind.MAINTENANCE: 'moodle_has_problem',
    SiteCheckKind.SERVER_PROBLEM: 'moodle_has_problem',
}


class _WorkerOfALogin(AsyncWorker):
    "Asks an address that is perhaps no Moodle, and tells the kinds of failures apart."

    # The user has to decide about the address first. With the SiteCheckError
    decision_needed = Signal(object)
    # Nothing was saved. With the OldCookiesError
    old_cookies_left = Signal(object)
    login_rejected = Signal()
    connection_failed = Signal(str)
    apps_refused = Signal(str)
    moodle_has_problem = Signal(str)
    encryption_missing = Signal()
    login_failed = Signal(str)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, address: str, allow_http: bool) -> None:
        "The last two as check_site() takes them"
        super().__init__()
        self.config = config
        self.opts = opts
        self.address = address
        self.allow_http = allow_http

    async def do_work(self) -> None:
        try:
            session = Session(self.opts, self.config)
            await self._log_in(session, check_site(session, self.address, allow_http=self.allow_http))
        except SiteCheckError as e:
            if e.kind in _SIGNALS_OF_A_FAILED_CHECK:
                logging.info('No login at this address: %s', e.kind.name)
                getattr(self, _SIGNALS_OF_A_FAILED_CHECK[e.kind]).emit(e.details)
            else:
                self.decision_needed.emit(e)
        except OldCookiesError as e:
            self.old_cookies_left.emit(e)
        except Exception as e:
            self._report(e)

    async def _log_in(self, session: Session, site_check: SiteCheck) -> None:
        raise NotImplementedError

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
            self.encryption_missing.emit()
        else:
            self.login_failed.emit(explain_failed_login(error))


class LoginWorker(_WorkerOfALogin):
    """Performs username/password login to obtain a Moodle token."""

    login_successful = Signal()

    def __init__(
        self, config: ConfigHelper, opts: MoodleDlOpts, address: str, allow_http: bool, username: str, password: str
    ) -> None:
        super().__init__(config, opts, address, allow_http)
        self.username = username
        self.password = password

    async def _log_in(self, session: Session, site_check: SiteCheck) -> None:
        log_in_with_password(session, site_check.site, self.username, self.password)
        self.login_successful.emit()


class TokenLoginWorker(_WorkerOfALogin):
    login_successful = Signal()

    def __init__(
        self,
        config: ConfigHelper,
        opts: MoodleDlOpts,
        address: str,
        allow_http: bool,
        token: str,
        private_token: str | None,
    ) -> None:
        super().__init__(config, opts, address, allow_http)
        self.token = token
        self.private_token = private_token

    async def _log_in(self, session: Session, site_check: SiteCheck) -> None:
        save_login(session, site_check.site, self.token, self.private_token)
        self.login_successful.emit()


class StartWebLoginWorker(_WorkerOfALogin):
    "Prepares the login on a web page, and finds out whether the built-in browser can show it, if it is wanted."

    # With the WebLogin, and with the BrowserFault or None
    web_login_started = Signal(object, object)

    def __init__(
        self, config: ConfigHelper, opts: MoodleDlOpts, address: str, allow_http: bool, wants_built_in_browser: bool
    ) -> None:
        super().__init__(config, opts, address, allow_http)
        self.wants_built_in_browser = wants_built_in_browser

    async def _log_in(self, _session: Session, site_check: SiteCheck) -> None:
        web_login = start_web_login(site_check)
        fault = await find_browser_fault() if self.wants_built_in_browser else None
        self.web_login_started.emit(web_login, fault)


class SSOTokenWorker(AsyncWorker):
    "Checks and saves the answer of the login on a web page."

    login_successful = Signal()
    # With the WebAnswerProblem. Nothing was saved.
    answer_refused = Signal(object)
    # Nothing was saved. With the OldCookiesError
    old_cookies_left = Signal(object)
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
            self.answer_refused.emit(e.problem)
        except OldCookiesError as e:
            self.old_cookies_left.emit(e)
        except Exception as e:
            self.login_failed.emit(explain_failed_login(e))


class SaveLoginWorker(AsyncWorker):
    "Tries once more to save a login that has already worked."

    login_successful = Signal()
    # With the OldCookiesError
    old_cookies_left = Signal(object)
    login_failed = Signal(str)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, login: CheckedLogin) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self.login = login

    async def do_work(self) -> None:
        try:
            save_checked_login(Session(self.opts, self.config), self.login)
            self.login_successful.emit()
        except OldCookiesError as e:
            self.old_cookies_left.emit(e)
        except Exception as e:
            self.login_failed.emit(explain_failed_login(e))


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

    fetch_finished = Signal(list, object)  # emits (changed_courses, plan)
    # Another run works with the folder, so nothing was done. Emits the RunLockedError.
    folder_is_busy = Signal(object)
    # The paths in the database lead to the new place now. The scan goes on.
    moved_folder_followed = Signal()
    # The user has to decide first, so nothing was done. Emits the Move.
    move_is_unclear = Signal(object)

    def __init__(
        self, config: ConfigHelper, opts: MoodleDlOpts, uses_files_here: bool = False, keeps_old_paths: bool = False
    ) -> None:
        """
        @param uses_files_here: The answer to a move that is not clear
        @param keeps_old_paths: Do not ask about a move that can wait
        """
        super().__init__()
        self.config = config
        self.opts = opts
        self.uses_files_here = uses_files_here
        self.keeps_old_paths = keeps_old_paths
        self.control = RunControl()

    async def do_work(self) -> None:
        session = Session(self.opts, self.config)
        try:
            with run_lock(session):
                if not self._is_folder_settled(session):
                    return
                logging.info('Checking for changes...')
                plan = await plan_sync(session, self.control, keep_always_skipped=True)
        except RunLockedError as e:
            self.folder_is_busy.emit(e)
        except RunStoppedError:
            logging.debug('The scan was stopped')
        else:
            # Without the lock, because the user can start the download at once.
            self.fetch_finished.emit(plan.courses, plan)

    def _is_folder_settled(self, session: Session) -> bool:
        try:
            move = find_move(session)
        except sqlite3.Error as error:
            # The scan reports it.
            logging.debug('The paths in the database were not checked: %s', error)
            return True
        if move is None:
            return True
        if move.kind is MoveKind.CLEAR or self.uses_files_here:
            follow(session, move)
            if move.is_another_place:
                self.moved_folder_followed.emit()
            return True
        if move.can_wait and self.keeps_old_paths:
            return True
        self.move_is_unclear.emit(move)
        return False

    def leave(self) -> None:
        self.control.request_stop()


class DownloadWorker(AsyncWorker):
    """
    Downloads what the user has not skipped, and sends the notifications. Both under one lock, otherwise another run
    could begin between them.
    """

    download_started = Signal(object)  # emits the DownloadService instance
    download_finished = Signal(list)  # emits list of failed task descriptions
    # Also if they could not be sent
    notify_finished = Signal()
    # In both cases nothing was done. The first one emits the RunLockedError.
    folder_is_busy = Signal(object)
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
            self.folder_is_busy.emit(e)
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

    def leave(self) -> None:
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


class LoadStoredFilesWorker(AsyncWorker):
    """Loads files of the database for a dialog."""

    files_fetched = Signal(list)

    def __init__(self, session: Session, load: Callable[[Session], list[Course]]) -> None:
        "@param load: From core/archive.py"
        super().__init__()
        self.session = session
        self.load = load

    async def do_work(self) -> None:
        self.files_fetched.emit(self.load(self.session))
