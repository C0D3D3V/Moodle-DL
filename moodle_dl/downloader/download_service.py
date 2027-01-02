import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor

from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.local_links import LocalLinks
from moodle_dl.downloader.stored_paths import StoredPaths
from moodle_dl.downloader.task import Task
from moodle_dl.http_connections import HttpConnections, cancel_and_wait
from moodle_dl.moodle.cookie_file import keep_cookies_encrypted
from moodle_dl.moodle.error_answers import MoodleErrorAnswer
from moodle_dl.moodle.pending_files import note_files_listed_only_once
from moodle_dl.types import Course, DlEvent, DownloadStatus, MoodleDlOpts, TaskState
from moodle_dl.utils import calc_speed, format_bytes, format_speed


class DownloadService:
    "Manages jobs to download, delete or create files of courses"

    # Each of these files started after the one before had failed, and was tried several times.
    MAX_FAILURES_IN_A_ROW = 3
    # More failures with the same error are reported as one.
    MAX_REPORTS_PER_ERROR = 5
    SECONDS_BEFORE_NOTE_OF_WAITING = 1

    def __init__(self, courses: list[Course], config: ConfigHelper, opts: MoodleDlOpts, database: StateRecorder):
        self.courses = courses
        self.config = config
        self.opts = opts
        self.database = database

        self.status = DownloadStatus()
        self._failures_in_a_row = 0
        # Whether these failures are overloads or missing databases
        self._counts_overloads = False
        # Seconds of time.monotonic()
        self._last_counted_failure = 0.0
        self._refusal_of_all_files: MoodleErrorAnswer | None = None
        self._unencrypted_servers_with_token: set[str] = set()
        self._connections = HttpConnections(opts.max_parallel_downloads, opts)
        self.all_tasks = self.gen_all_tasks()

    def gen_all_tasks(self) -> list:
        dl_options = self.config.get_download_options(self.opts)
        if dl_options.cookies_text is not None:
            dl_options.cookies_text = keep_cookies_encrypted(dl_options.cookies_text, dl_options.moodle_url)
        thread_pool = ThreadPoolExecutor(max_workers=self.opts.max_parallel_yt_dlp)
        thread_slots = asyncio.Semaphore(self.opts.max_parallel_yt_dlp)
        stored_paths = StoredPaths(self.database)
        all_tasks = []
        for course in self.courses:
            for course_file in course.files:
                if course_file.deleted is False:
                    task = Task(
                        task_id=self.status.files_to_download,
                        file=course_file,
                        course=course,
                        options=dl_options,
                        thread_pool=thread_pool,
                        thread_slots=thread_slots,
                        callback=self.status_callback,
                        stored_paths=stored_paths,
                        connections=self._connections,
                        is_moodle_overloaded=self._is_moodle_overloaded,
                    )
                    all_tasks.append(task)
                    if not task.is_local_move and isinstance(course_file.content_filesize, int):
                        self.status.bytes_to_download += course_file.content_filesize
                    self.status.files_to_download += 1
        return all_tasks

    def status_callback(self, event: DlEvent, task: Task, **extra_args):
        with self.status.lock:
            if event == DlEvent.RECEIVED:
                self.status.bytes_downloaded += extra_args['bytes_received']
            elif event == DlEvent.FAILED:
                self.status.files_failed += 1
                self._stop_if_moodle_refuses_all_files(task)
            elif event == DlEvent.FINISHED:
                if task.sends_token:
                    self._failures_in_a_row = 0
                if task.file.view_logging_mod is not None and not task.file.moved:
                    self.database.finish_logged_view(task.file)
                else:
                    self.database.save_file(task.file, task.course.id, task.course.fullname, task.moved_file)
                self.status.files_downloaded += 1
            elif event == DlEvent.NOT_AVAILABLE:
                self._failures_in_a_row = 0
                # Without an entry in the database, the next run tries again.
                self.status.files_not_available += 1
                if task.file.replaces_error_answer:
                    self.database.postpone_error_answer(task.file.old_file)
                elif task.file.pending_id is not None:
                    self.database.postpone_pending_file(task.file)
            elif event == DlEvent.OLD_FILE_RENAMED:
                self.database.store_new_path(task.file.old_file, extra_args.get('first_path'))
            elif event == DlEvent.WILL_MOVE_OLD_FILE:
                self.database.note_planned_move(task.file.old_file, extra_args['new_path'])
            elif event == DlEvent.WILL_REPLACE_ERROR_ANSWER:
                self.database.set_error_answer_being_replaced(task.file.old_file, True)
            elif event == DlEvent.ERROR_ANSWER_STAYS:
                self.database.set_error_answer_being_replaced(task.file.old_file, False)
            elif event == DlEvent.WILL_LOG_VIEW:
                self.database.start_logged_view(task.file, task.course.id, task.course.fullname)
            elif event == DlEvent.PARTLY_FINISHED:
                self.database.finish_logged_view(task.file)
            elif event == DlEvent.SENDS_TOKEN_UNENCRYPTED:
                self._warn_once_about(extra_args['server'])
            elif event == DlEvent.TOTAL_SIZE:
                self.status.bytes_to_download += extra_args['content_length']
            elif event == DlEvent.TOTAL_SIZE_UPDATE:
                self.status.bytes_to_download += extra_args['content_length_diff']

    def _warn_once_about(self, unencrypted_server: str) -> None:
        if unencrypted_server not in self._unencrypted_servers_with_token:
            self._unencrypted_servers_with_token.add(unencrypted_server)
            logging.warning(
                'The key to your account is sent to %s without encryption, because send_token_unencrypted_to allows'
                ' it.',
                unencrypted_server,
            )

    def _is_moodle_overloaded(self) -> bool:
        return self._counts_overloads and self._failures_in_a_row >= self.MAX_FAILURES_IN_A_ROW

    def _stop_if_moodle_refuses_all_files(self, failed_task: Task) -> None:
        error = failed_task.status.error
        if (
            self._refusal_of_all_files is not None
            or not failed_task.sends_token
            or not isinstance(error, MoodleErrorAnswer)
        ):
            return
        if error.is_overload != self._counts_overloads:
            self._counts_overloads = error.is_overload
            self._failures_in_a_row = 0
        if not error.can_pass_in_seconds:
            self._failures_in_a_row = 0
        elif failed_task.status.started_at >= self._last_counted_failure:
            # Files that are loaded at the same time fail in the same moment and count as one.
            self._failures_in_a_row += 1
            self._last_counted_failure = time.monotonic()

        has_too_many_failures = self._failures_in_a_row >= self.MAX_FAILURES_IN_A_ROW
        if error.concerns_all_files or (has_too_many_failures and not error.is_overload):
            logging.error('No more files are requested from Moodle in this run. %s', error)
            self._refusal_of_all_files = error
            for task in self.all_tasks:
                task.status.refusal_of_all_files = error

    def request_stop(self) -> None:
        "From any thread. Files that are not complete are skipped."
        for task in self.all_tasks:
            if task.status.state in (TaskState.INIT, TaskState.STARTED):
                task.request_skip()

    async def run(self):
        "Starts all tasks and issues status messages at regular intervals"
        if self.status.files_to_download > 0:
            logging.info('Download queue contains %d tasks', self.status.files_to_download)
        else:
            logging.debug('Download queue is empty')

        # delete files, that should be deleted
        self.database.batch_delete_files(self.courses)

        note_files_listed_only_once(((task.course.id, task.file) for task in self.all_tasks), self.database)

        if len(self.all_tasks) > 0:
            async with self._connections:
                await self._run_all_tasks()

        await asyncio.to_thread(self._link_documents_to_local_files)

    async def _run_all_tasks(self):
        status_logger_task = asyncio.create_task(self.log_download_status())
        dl_tasks = set()
        try:
            for task in self.all_tasks:
                if len(dl_tasks) >= self.opts.max_parallel_downloads:
                    # Wait for some download to finish before adding a new one
                    _done, dl_tasks = await asyncio.wait(dl_tasks, return_when=asyncio.FIRST_COMPLETED)
                dl_tasks.add(asyncio.create_task(task.run()))

            # Wait for the remaining downloads to finish
            await asyncio.wait(dl_tasks)
        finally:
            asyncio.get_running_loop().call_later(self.SECONDS_BEFORE_NOTE_OF_WAITING, _note_unfinished_work, dl_tasks)
            # Without its connections, a task that still runs would report a failed download.
            await cancel_and_wait({status_logger_task, *dl_tasks})

        for error in self._get_error_answers(self.get_failed_tasks()):
            if error.concerns_all_files or error.other_affected_files > 0:
                was_logged = self._refusal_of_all_files is not None and error.code == self._refusal_of_all_files.code
                logging.log(logging.INFO if was_logged else logging.ERROR, '%s', error)

    def _link_documents_to_local_files(self):
        try:
            changed = LocalLinks(self.database).update_documents()
        except Exception as err:
            # The downloads are complete, and the next run tries again.
            logging.error('The saved pages could not be linked to the downloaded files: %r', err)
            return
        if changed > 0:
            logging.info('Linked %d saved pages to the downloaded files', changed)

    async def log_download_status(self):
        last_bytes_downloaded = 0
        last_status_timestamp = time.time()
        while True:
            # Print every 2 sec the current status
            await asyncio.sleep(2)

            percentage = None
            if self.status.bytes_to_download != 0:
                percentage = int(self.status.bytes_downloaded * 100 / self.status.bytes_to_download)
                if percentage > 100 or percentage < 0:
                    percentage = None
            if percentage is None:
                percentage = ' NA%'
            else:
                percentage = f'{percentage:3}%'

            speed = calc_speed(last_status_timestamp, time.time(), self.status.bytes_downloaded - last_bytes_downloaded)
            last_status_timestamp = time.time()
            last_bytes_downloaded = self.status.bytes_downloaded

            files_done = self.status.files_downloaded + self.status.files_failed + self.status.files_not_available
            message_line = (
                f'Total: {percentage}'
                + f' {format_bytes(self.status.bytes_downloaded):>5} / {format_bytes(self.status.bytes_to_download):<5}'
                + f' | Done: {files_done:>5}'
                + f' / {self.status.files_to_download:<5}'
                + f' | Speed: {format_speed(speed)}'
            )
            if self.status.files_failed > 0:
                message_line += f' | Failed: {self.status.files_failed}'
            if self.status.files_not_available > 0:
                message_line += f' | Not available: {self.status.files_not_available}'

            logging.info(message_line)

    def get_failed_tasks(self) -> list[Task]:
        "@return: The failed downloads. If Moodle sent the same error for many files, the first one stands for all."
        failed_tasks = [task for task in self.all_tasks if task.status.state == TaskState.FAILED]
        tasks_of_error: dict[str, list[Task]] = {}
        for task in failed_tasks:
            if isinstance(error := task.status.error, MoodleErrorAnswer):
                tasks_of_error.setdefault(error.code or error.reason, []).append(task)

        omitted_ids = set()
        for first_task, *other_tasks in tasks_of_error.values():
            error = first_task.status.error
            if other_tasks and (error.concerns_all_files or len(other_tasks) >= self.MAX_REPORTS_PER_ERROR):
                error.other_affected_files = len(other_tasks)
                omitted_ids.update(task.task_id for task in other_tasks)
        return [task for task in failed_tasks if task.task_id not in omitted_ids]

    @staticmethod
    def _get_error_answers(tasks: list[Task]) -> list[MoodleErrorAnswer]:
        return [task.status.error for task in tasks if isinstance(task.status.error, MoodleErrorAnswer)]


def _note_unfinished_work(dl_tasks: set[asyncio.Task]) -> None:
    if not all(task.done() for task in dl_tasks):
        logging.info('Stopped. Moodle-DL still has to finish its work on a file and then ends by itself. Please wait.')
