import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from typing import ClassVar

from PySide6.QtCore import QThread, Signal

from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.error_text import describe_error, describe_error_with_type, describe_traceback
from moodle_dl.moodle.core_handler import CoreHandler
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError
from moodle_dl.types import MoodleDlOpts, TaskState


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
    # The user name or the password is wrong.
    login_rejected = Signal()
    connection_failed = Signal(str)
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
            service = MoodleService(self.config, self.opts)
            token, privatetoken = service.obtain_login_token(self.username, self.password, self.moodle_url)
            self.config.set_moodle_URL(self.moodle_url)
            self.config.set_tokens(token, privatetoken)
            self.login_successful.emit()
        except RequestRejectedError as e:
            if e.error_code == 'invalidlogin':
                self.login_rejected.emit()
            else:
                self.login_failed.emit(describe_error(e))
        except ConnectionError as e:
            self.connection_failed.emit(describe_error(e))
        except (RuntimeError, ValueError) as e:
            self.login_failed.emit(describe_error(e))
        except Exception as e:
            self.login_failed.emit(describe_error_with_type(e))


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
            result = MoodleService.extract_token(self.callback_url)
            if result is None:
                self.login_failed.emit(self.tr('Could not extract token from SSO response.'))
                return
            token, privatetoken = result
            self.config.set_moodle_URL(self.moodle_url)
            self.config.set_tokens(token, privatetoken)
            self.login_successful.emit()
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
            token = self.config.get_token()
            moodle_url = self.config.get_moodle_URL()
            request_helper = RequestHelper(self.config, self.opts, moodle_url, token)
            core_handler = CoreHandler(request_helper)

            service = MoodleService(self.config, self.opts)
            user_id, version = service.get_user_id_and_version(core_handler)

            courses_list = core_handler.fetch_courses(user_id)
            result = []
            for c in courses_list:
                result.append({'id': c.id, 'fullname': c.fullname})
            self.courses_fetched.emit(result)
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

            failed = []
            for task in self.download_service.get_failed_tasks():
                if task.status.skip_requested:
                    continue
                failed.append(f'{task.file.content_filename}: {task.status.get_error_text()}')

            self.download_finished.emit(failed)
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


class TestTelegramWorker(AsyncWorker):
    """Sends a test message via Telegram."""

    test_successful = Signal()
    test_failed = Signal(str)

    def __init__(self, token: str, chat_id: str) -> None:
        super().__init__()
        self.token = token
        self.chat_id = chat_id

    async def do_work(self) -> None:
        try:
            from moodle_dl.notifications.telegram.telegram_shooter import (
                TelegramShooter,
            )

            shooter = TelegramShooter(self.token, self.chat_id)
            shooter.send('Moodle-DL GUI: Test message')
            self.test_successful.emit()
        except Exception as e:
            self.test_failed.emit(describe_error(e))


class TestDiscordWorker(AsyncWorker):
    """Sends a test message via Discord."""

    test_successful = Signal()
    test_failed = Signal(str)

    def __init__(self, webhook_urls: list) -> None:
        super().__init__()
        self.webhook_urls = webhook_urls

    async def do_work(self) -> None:
        try:
            from moodle_dl.notifications.discord.discord_shooter import DiscordShooter

            for webhook_url in self.webhook_urls:
                DiscordShooter(webhook_url).send_msg('Moodle-DL GUI: Test message')
            self.test_successful.emit()
        except Exception as e:
            self.test_failed.emit(describe_error(e))


class TestMailWorker(AsyncWorker):
    """Sends a test email via SMTP."""

    test_successful = Signal()
    test_failed = Signal(str)

    def __init__(self, sender: str, host: str, port: int, username: str, password: str, target: str) -> None:
        super().__init__()
        self.sender = sender
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.target = target

    async def do_work(self) -> None:
        try:
            from moodle_dl.notifications.mail.mail_shooter import MailShooter

            shooter = MailShooter(self.sender, self.host, self.port, self.username, self.password)
            shooter.send(self.target, 'Moodle-DL GUI: Test', '<p>This is a test message from Moodle-DL GUI.</p>', {})
            self.test_successful.emit()
        except Exception as e:
            self.test_failed.emit(describe_error(e))


class TestNtfyWorker(AsyncWorker):
    """Sends a test message via ntfy."""

    test_successful = Signal()
    test_failed = Signal(str)

    def __init__(self, topic: str, server: str) -> None:
        super().__init__()
        self.topic = topic
        self.server = server or None

    async def do_work(self) -> None:
        try:
            from moodle_dl.notifications.ntfy.ntfy_shooter import NtfyShooter

            shooter = NtfyShooter(self.topic, self.server)
            shooter.send('Moodle-DL GUI: Test', 'This is a test message from Moodle-DL GUI.')
            self.test_successful.emit()
        except Exception as e:
            self.test_failed.emit(describe_error(e))


class TestXmppWorker(AsyncWorker):
    """Sends a test message via XMPP."""

    test_successful = Signal()
    test_failed = Signal(str)

    def __init__(self, jid: str, password: str, recipient: str) -> None:
        super().__init__()
        self.jid = jid
        self.password = password
        self.recipient = recipient

    async def do_work(self) -> None:
        try:
            from moodle_dl.notifications.xmpp.xmpp_shooter import XmppShooter

            shooter = XmppShooter(self.jid, self.password, self.recipient)
            shooter.send('Moodle-DL GUI: Test message')
            self.test_successful.emit()
        except Exception as e:
            self.test_failed.emit(describe_error(e))


class NotifyWorker(AsyncWorker):
    """Sends post-download notifications via all configured services."""

    notify_finished = Signal()

    def __init__(self, config: ConfigHelper, database: object) -> None:
        super().__init__()
        self.config = config
        self.database = database

    async def do_work(self) -> None:
        from moodle_dl.notifications import get_all_notify_services
        from moodle_dl.notifications.notifier import notify_about_pending_changes

        notify_about_pending_changes(get_all_notify_services(self.config), self.database)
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
        token = self.config.get_token()
        moodle_url = self.config.get_moodle_URL()
        request_helper = RequestHelper(self.config, self.opts, moodle_url, token)
        core_handler = CoreHandler(request_helper)
        sections = core_handler.fetch_sections(self.course_id)
        self.sections_fetched.emit(sections)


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
