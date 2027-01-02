import asyncio
import contextlib
import functools
import logging
import sqlite3
import sys
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import replace
from typing import ClassVar

from PySide6.QtCore import QThread, Signal

from moodle_dl.config import ConfigHelper
from moodle_dl.core.courses import fetch_courses, fetch_sections
from moodle_dl.core.errors import LoggedOutError, LoginNeededError
from moodle_dl.core.improving_pages import Improvement, PathsNotSettledError, find_old_pages, improve_old_pages
from moodle_dl.core.left_out_courses import tell_about_left_out_courses
from moodle_dl.core.moved_folder import Move, MoveKind, UnreadableDatabaseError, find_move, follow
from moodle_dl.core.moved_moodle import find_noted_address, follow_moved_moodle
from moodle_dl.core.post_sync_command import run_post_sync_command
from moodle_dl.core.public_courses import fetch_chosen_public_courses
from moodle_dl.core.run_control import RunControl, RunPhase, RunStoppedError
from moodle_dl.core.run_lock import RunLockedError, run_lock, wait_for_the_end_of_other_runs
from moodle_dl.core.session import Session
from moodle_dl.core.sync import (
    OutdatedPlanError,
    SyncPlan,
    download,
    find_files_to_move,
    find_needed_login,
    is_news_overdue,
    plan_sync,
    report_failed_command,
    report_failed_run,
    send_news,
)
from moodle_dl.error_text import describe_error, describe_error_with_type, describe_traceback
from moodle_dl.notifications.notification_service import NotificationService
from moodle_dl.types import Course, MoodleDlOpts


def _log_error(error: BaseException) -> None:
    logging.error('Worker error (%s): %s', type(error).__name__, describe_error(error))
    logging.debug(describe_traceback(error))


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
        self._thread_id: int | None = None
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

    @classmethod
    def log_running(cls) -> None:
        "Which workers hold up the end of the program, and where"
        frames = sys._current_frames()
        for worker in list(cls._running):
            frame = frames.get(worker._thread_id)
            place = ''.join(traceback.format_stack(frame)) if frame is not None else 'not in Python'
            logging.warning('%s did not end in time and is stopped', type(worker).__name__)
            logging.debug('It is here:\n%s', place)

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
        self._thread_id = threading.get_ident()
        try:
            # At its end it also cancels the tasks that do_work() has started, and waits for them.
            asyncio.run(self._do_cancellable_work())
        except asyncio.CancelledError:
            logging.debug('%s was cancelled', type(self).__name__)
            # Without any answer, the page would wait forever.
            self.error_occurred.emit(self.tr('The work was stopped before it was done.'))
        except Exception as e:
            self._show_error(e)

    def _show_error(self, error: Exception) -> None:
        _log_error(error)
        self.error_occurred.emit(describe_error(error))

    async def do_work(self) -> None:
        raise NotImplementedError


class FetchCoursesWorker(AsyncWorker):
    """Fetches the list of courses available to the user."""

    # The own ones, and the ChosenPublicCourses
    courses_fetched = Signal(list, object)
    login_needed = Signal(object)  # emits the LoginNeededError

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts

    async def do_work(self) -> None:
        try:
            session = Session(self.opts, self.config)
            courses = fetch_courses(session)
            public_courses = fetch_chosen_public_courses(session, {course.id: course.fullname for course in courses})
            self.courses_fetched.emit(
                [{'id': course.id, 'fullname': course.fullname} for course in courses], public_courses
            )
        except LoginNeededError as e:
            logging.error('%s', describe_error(e))
            self.login_needed.emit(e)
        except (ConnectionError, ValueError, RuntimeError) as e:
            self.error_occurred.emit(describe_error(e))
        except Exception as e:
            self.error_occurred.emit(describe_error_with_type(e))


def _send_to_channels(config: ConfigHelper, send: Callable[[list[NotificationService]], object]) -> None:
    try:
        from moodle_dl.notifications import get_all_notify_services

        send(get_all_notify_services(config))
    except Exception as e:
        # The page has shown the result already.
        logging.error('The notifications could not be sent: %s', describe_error_with_type(e))
        logging.debug(describe_traceback(e))


class _ChannelWorker(AsyncWorker):
    """
    Sends something to the notification channels, and ends between two of them when nobody waits any more. It has no run
    lock, because a channel that hangs can need a minute, and no scan or download should wait for that.
    """

    def __init__(self, config: ConfigHelper) -> None:
        super().__init__()
        self.config = config
        self._was_left = False

    def leave(self) -> None:
        self._was_left = True

    async def do_work(self) -> None:
        _send_to_channels(self.config, self._send)

    def _send(self, services: list[NotificationService]) -> None:
        raise NotImplementedError


class ReportWorker(_ChannelWorker):
    "Tells about an error that ended a run."

    def __init__(self, config: ConfigHelper, error: BaseException) -> None:
        super().__init__(config)
        self.error = error

    def _send(self, services: list[NotificationService]) -> None:
        for service in services:
            if self._was_left:
                return
            report_failed_run([service], self.error)


class LeftOutCoursesWorker(_ChannelWorker):
    "Tells about the courses that a scan left out."

    def __init__(self, config: ConfigHelper, plan: SyncPlan) -> None:
        super().__init__(config)
        self.plan = plan

    def _send(self, services: list[NotificationService]) -> None:
        tell_about_left_out_courses(
            services, self.plan.database, self.plan.scanned_courses, is_stopped=lambda: self._was_left
        )


class _RunWorker(AsyncWorker):
    "One part of a sync. The page shows its error and starts the ReportWorker."

    # Emits the exception.
    run_failed = Signal(object)
    # The post_sync_command, with its name
    command_started = Signal(str)
    command_ended = Signal(object)  # emits the CommandResult

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self.control = RunControl(self._on_phase)
        self._was_left = False

    def _on_phase(self, phase: RunPhase) -> None:
        if phase is RunPhase.RUNNING_COMMAND:
            self.command_started.emit(self.control.command_name)

    def leave(self) -> None:
        "The window closes, or the user logs out or stops the scan. The next run sends the notifications."
        self._was_left = True
        self.control.request_stop()

    def stop_command(self) -> None:
        "Only while the command runs. The result of the run stays."
        self.control.request_stop()

    def _send_news(self, plan: SyncPlan, failed_tasks: list) -> list[Course]:
        "@return: The changes for _run_command(). If the news could not be sent at all, the next run does both."
        changes: list[Course] = []
        self._use_channels(lambda services: changes.extend(send_news(services, plan.database, failed_tasks) or ()))
        return changes

    def _run_command(self, session: Session, changes: list[Course]) -> None:
        "After all messages, because it can need an hour."
        result = run_post_sync_command(session, changes, self.control, is_left=lambda: self._was_left)
        if result is not None:
            self.command_ended.emit(result)
            if result.failure is not None:
                self._use_channels(lambda services: report_failed_command(services, result))

    def _fail(self, error: Exception) -> None:
        _log_error(error)
        self.run_failed.emit(error)

    def _use_channels(self, send: Callable[[list[NotificationService]], object]) -> None:
        if not self._was_left:
            _send_to_channels(self.config, send)


class FetchWorker(_RunWorker):
    """
    Fetches current Moodle state and emits changed courses for preview. Also sends what an earlier run could not send,
    if there is nothing to download.
    """

    fetch_finished = Signal(list, object)  # emits (changed_courses, plan)
    # Another run works with the folder, so nothing was done. Emits the RunLockedError.
    folder_is_busy = Signal(object)
    # The paths in the database lead to the new place now. The scan goes on.
    moved_folder_followed = Signal()
    # The archive gets the new address of the Moodle now. Then the scan goes on, and the second one tells whether
    # something was changed.
    moved_moodle_found = Signal()
    moved_moodle_followed = Signal(bool)
    # The user has to decide first, so nothing was done. Emits the Move.
    move_is_unclear = Signal(object)
    login_needed = Signal(object)  # emits the LoginNeededError

    def __init__(
        self,
        config: ConfigHelper,
        opts: MoodleDlOpts,
        accepted_move: Move | None = None,
        keeps_old_paths: bool = False,
    ) -> None:
        """
        @param accepted_move: One that is not clear, and the user has said that he wants the files here
        @param keeps_old_paths: Do not ask about a move that can wait
        """
        super().__init__(config, opts)
        self._accepted_move = accepted_move
        self.keeps_old_paths = keeps_old_paths

    async def do_work(self) -> None:
        session = Session(self.opts, self.config)
        try:
            # The lock lies in a folder that config.json names.
            self.config.check_settings_of_a_run()
            with run_lock(session):
                if not self._is_folder_settled(session):
                    return
                if find_noted_address(self.config) is not None:
                    self.moved_moodle_found.emit()
                    self.moved_moodle_followed.emit(follow_moved_moodle(session))
                logging.info('Checking for changes...')
                plan = await plan_sync(session, self.control, keep_always_skipped=True)
                plan = replace(plan, files_to_move=find_files_to_move(session, plan))
        except RunLockedError as e:
            self.folder_is_busy.emit(e)
        except RunStoppedError:
            logging.debug('The scan was stopped')
        except LoginNeededError as e:
            logging.error('%s', describe_error(e))
            self.login_needed.emit(e)
        except Exception as e:
            self._fail(e)
        else:
            # Without the lock, because the user can start the download at once.
            self.fetch_finished.emit(plan.courses, plan)
            self._send_overdue_news(session, plan)

    def _send_overdue_news(self, session: Session, plan: SyncPlan) -> None:
        try:
            if is_news_overdue(session, plan):
                with run_lock(session):
                    self._run_command(session, self._send_news(plan, []))
        except RunLockedError:
            logging.debug('Another run has begun, and it sends the news of the earlier ones')
        except Exception as e:
            # The scan has worked.
            _log_error(e)

    def _is_folder_settled(self, session: Session) -> bool:
        try:
            move = find_move(session)
        except UnreadableDatabaseError:
            raise
        except sqlite3.Error as error:
            # The scan reports it.
            logging.debug('The paths in the database were not checked: %s', error)
            return True
        if move is None:
            return True
        # Since the answer, somebody can have chosen other folders.
        is_accepted = self._accepted_move is not None and self._accepted_move.saved_folders == move.saved_folders
        if move.kind is MoveKind.CLEAR or is_accepted:
            if not follow(session, move):
                return self._is_folder_settled(session)
            if move.is_another_place:
                self.moved_folder_followed.emit()
            return True
        if move.can_wait and self.keeps_old_paths:
            return True
        if self.control.is_stop_requested:
            raise RunStoppedError
        self.move_is_unclear.emit(move)
        return False


class DownloadWorker(_RunWorker):
    """
    Downloads what the user has not skipped, sends the notifications and runs the command. All under one lock,
    otherwise another run could begin between them.
    """

    download_started = Signal(object)  # emits the DownloadService instance
    download_finished = Signal(list)  # emits list of failed task descriptions
    # Before download_finished, whose list then has only the failures with another reason
    login_needed = Signal(object)  # emits the LoginNeededError
    # Also if they could not be sent
    notify_finished = Signal()
    # In both cases nothing was done. The first one emits the RunLockedError.
    folder_is_busy = Signal(object)
    plan_outdated = Signal()

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, plan: SyncPlan) -> None:
        super().__init__(config, opts)
        self.plan = plan

    def _on_phase(self, phase: RunPhase) -> None:
        super()._on_phase(phase)
        if phase is RunPhase.DOWNLOADING:
            self.download_started.emit(self.control.download)

    async def do_work(self) -> None:
        session = Session(self.opts, self.config)
        try:
            with run_lock(session):
                failed_tasks = await download(session, self.plan, self.control)
                needed_login, failed_tasks = await find_needed_login(session, failed_tasks, self.control)
                if needed_login is not None:
                    logging.error('%s', describe_error(needed_login))
                    self.login_needed.emit(needed_login)
                self.download_finished.emit(
                    [f'{task.file.content_filename}: {task.status.get_error_text()}' for task in failed_tasks]
                )
                changes = self._send_news(self.plan, failed_tasks)
                # Somebody has logged out on purpose.
                if needed_login is not None and not isinstance(needed_login, LoggedOutError):
                    self._use_channels(lambda services: report_failed_run(services, needed_login))
                self._run_command(session, changes)
        except RunLockedError as e:
            self.folder_is_busy.emit(e)
        except OutdatedPlanError:
            self.plan_outdated.emit()
        except Exception as e:
            self._fail(e)
        else:
            self.notify_finished.emit()

    def request_cancel(self) -> None:
        """Request cancellation of all downloads. The user hears about what has arrived."""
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


class PublicCourseWorker(AsyncWorker):
    "One question of the window for public courses. It saves nothing."

    done = Signal(object)
    failed = Signal(object)  # emits the error

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, ask: Callable[[Session], object]) -> None:
        super().__init__()
        self._session = Session(opts, config)
        self._ask = ask

    async def do_work(self) -> None:
        self.done.emit(self._ask(self._session))

    def _show_error(self, error: Exception) -> None:
        _log_error(error)
        self.failed.emit(error)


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


class _OldPagesWorker(AsyncWorker):
    "For one improvement of saved pages, see core/improving_pages.py"

    # Nothing was read or changed.
    paths_not_settled = Signal()

    def __init__(self, session: Session, improvement: Improvement) -> None:
        super().__init__()
        self.session = session
        self.improvement = improvement
        self._stop = threading.Event()

    def leave(self) -> None:
        self._stop.set()

    def cancel(self) -> None:
        self._stop.set()

    async def do_work(self) -> None:
        try:
            self._work()
        except PathsNotSettledError:
            self.paths_not_settled.emit()

    def _work(self) -> None:
        raise NotImplementedError


class FindOldPagesWorker(_OldPagesWorker):
    """Counts the pages that can be improved."""

    counted = Signal(int, int)  # emits the number of these, and of those that stay because somebody has changed them

    def _work(self) -> None:
        pages = find_old_pages(self.session, self.improvement, self._stop)
        self.counted.emit(len(pages.old), len(pages.changed))


class ImproveOldPagesWorker(_OldPagesWorker):
    """Improves them. After leave() it finishes the page in work."""

    progressed = Signal(int, int)  # emits the number of finished pages and of all
    improved = Signal(object)  # emits the ImprovementResult
    # Another run works with the folder, so nothing was done. Emits the RunLockedError.
    folder_is_busy = Signal(object)

    def _work(self) -> None:
        try:
            with run_lock(self.session):
                result = improve_old_pages(self.session, self.improvement, self._stop, self.progressed.emit)
        except RunLockedError as error:
            self.folder_is_busy.emit(error)
        else:
            # Without the lock, because a scan can start at once.
            self.improved.emit(result)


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
