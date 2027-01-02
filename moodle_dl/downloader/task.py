import asyncio
import contextlib
import errno
import logging
import os
import posixpath
import re
import shutil
import sys
import threading
import time
import urllib
import urllib.parse as urlparse
import urllib.request
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from email.utils import unquote
from io import StringIO
from pathlib import Path
from urllib.error import ContentTooShortError

import aiohttp
import html2text
from yarl import URL
from yt_dlp.utils import DownloadCancelled

from moodle_dl.bundled_tools import with_paths_of_tools
from moodle_dl.config import problem_of_yt_dlp_options
from moodle_dl.downloader.errors import (
    MissingCookiesError,
    OpenedOnlyOnceError,
    PartlyDownloadedActivityError,
    VideoDownloadError,
)
from moodle_dl.downloader.existing_folders import reuse_folders_cut_longer
from moodle_dl.downloader.external_program import ExternalProgram, ProgramResult, find_command
from moodle_dl.downloader.extractors import add_additional_extractors
from moodle_dl.downloader.file_work import finish_in_thread, open_in_thread
from moodle_dl.downloader.guarded_clients import GuardedYoutubeDL, trace_config_of_guard
from moodle_dl.downloader.skippable_wait import SkippableWait
from moodle_dl.downloader.stored_paths import StoredPaths, is_same_folder
from moodle_dl.error_text import describe_error_with_type, describe_traceback
from moodle_dl.http_connections import HttpConnections, HttpSession
from moodle_dl.moodle.error_answers import (
    MoodleErrorAnswer,
    check_address_of_answer,
    check_downloaded_answer,
    check_for_maintenance,
    check_status_of_answer,
    has_date_of_error,
    is_saved_error_answer,
)
from moodle_dl.moodle.login_guard import AddressForSecrets, TokenGuard, find_address_for_secrets
from moodle_dl.moodle.page_guard import MoodlePageGuard, MoodlePageRefusedError, find_path_on_moodle
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE
from moodle_dl.moodle.unfinished_html import end_unfinished_markup
from moodle_dl.moodle.view_logging import RETRY_ADVICE
from moodle_dl.names_of_activities import has_own_folder
from moodle_dl.types import (
    Course,
    DlEvent,
    DownloadOptions,
    DownloadSkippedError,
    File,
    HeadInfo,
    MoodleURL,
    MovedFile,
    TaskState,
    TaskStatus,
)
from moodle_dl.utils import (
    LINK_TEMPLATES,
    MoodleDLCookieJar,
    Timer,
    convert_to_aiohttp_cookie_jar,
    format_bytes,
    format_seconds,
    timeconvert,
)
from moodle_dl.utils import PathTools as PT


def convert_description_to_markdown(text: str) -> str:
    h2t_handler = html2text.HTML2Text()
    # Otherwise lines are also broken after a hyphen inside an address. <address> is always broken.
    h2t_handler.wrap_links = False
    h2t_handler.use_automatic_links = False
    return h2t_handler.handle(end_unfinished_markup(text)).strip()


class Task:
    "Task is responsible to download or create a file"

    MAX_DL_RETRIES = 3
    # After an error of Moodle that can pass, before the second and the third try
    SECONDS_BEFORE_RETRIES = (2, 8)
    SECONDS_BETWEEN_MOVES = (0.2, 0.5, 1, 2, 3, 3.5)
    # Timeout, conflict, too many requests
    RETRYABLE_STATUSES = (408, 409, 429)
    # Also an overloaded server. Links to other sites are not tried again after a HEAD request with this status, because
    # sites that keep out programs send it in every run.
    RETRYABLE_STATUSES_OF_DOWNLOADS = (*RETRYABLE_STATUSES, 503)
    MISSING_COOKIES = 'Moodle cookies are missing. Set a private token so that moodle-dl can obtain moodle cookies'

    RQ_HEADER = {
        'User-Agent': (
            'Mozilla/5.0 (Linux; Android 7.1.1; Moto G Play Build/NPIS26.48-43-2; wv) AppleWebKit/537.36'
            + ' (KHTML, like Gecko) Version/4.0 Chrome/71.0.3578.99 Mobile Safari/537.36 MoodleMobile'
        ),
        'Content-Type': 'application/x-www-form-urlencoded',
        'Accept-Encoding': 'identity',
    }

    def __init__(
        self,
        task_id: int,
        file: File,
        course: Course,
        options: DownloadOptions,
        thread_pool: ThreadPoolExecutor,
        thread_slots: asyncio.Semaphore,
        callback: Callable[[], None],
        stored_paths: StoredPaths,
        connections: HttpConnections,
        is_moodle_overloaded: Callable[[], bool],
    ):
        self.task_id = task_id
        self.file = file
        self.course = course
        self.opts = options
        self.thread_pool = thread_pool
        self._thread_slots = thread_slots
        self.callback = callback
        self._connections = connections
        self._is_moodle_overloaded = is_moodle_overloaded

        self.destination = self.gen_path(options.download_path, course, file)
        self.filename = course.naming.to_valid_name(self.file.content_filename, is_file=True)
        self.status = TaskStatus()
        self._skippable = SkippableWait(self.status)

        # Only these files may be deleted when the task fails. All others belong to the student or to other tasks.
        self._created_files: set[str] = set()
        # A folder comes before the folders in it.
        self._created_folders: list[str] = []

        self._path_before_rename = ''
        # Of an old version that an ended run renamed
        self._first_path = stored_paths.first_paths.get(file.old_file.file_id, '') if file.old_file else ''
        # By the temporary path of a file
        self._wanted_paths: dict[str, str] = {}

        self._stored_paths = stored_paths
        # Asked before any task runs, because later another file can be at the old path.
        self._previous = stored_paths.claim_previous_place(
            file,
            PT.get_path_as_saved(str(Path(self.destination) / self._name_from_moodle()))
            if self._has_name_from_moodle()
            else None,
        )

    def request_skip(self) -> None:
        "From any thread. A download that waits for a server ends at once, yt-dlp with its next request or data."
        self._skippable.request_skip()

    @contextlib.asynccontextmanager
    async def _free_thread(self) -> AsyncIterator[None]:
        "A job that waits in the thread pool could not be skipped."
        await self._skippable.wait_for(self._thread_slots.acquire())
        try:
            if self.status.skip_requested:
                raise DownloadSkippedError()
            yield
        finally:
            self._thread_slots.release()

    @property
    def moved_file(self) -> MovedFile | None:
        "Set if the task has finished and the file is at another path than before."
        old_path = self._first_path or self._previous.path_in_links
        if (
            old_path in ('', self.file.saved_to)
            or self.status.state in (TaskState.INIT, TaskState.FAILED)
            or not os.path.isfile(self.file.saved_to)
        ):
            return None
        return MovedFile(old_path, self.file.saved_to)

    def _has_name_from_moodle(self) -> bool:
        "All other files get their name or extension during the download."
        return not self.file.module_modname.startswith(('url', 'index_mod', 'cookie_mod')) and not str(
            self.file.content_fileurl
        ).startswith('data:')

    def _name_from_moodle(self) -> str:
        if self.file.content_type == 'description':
            return self.filename + '.md'
        return self.filename + ('.html' if self.file.content_type == 'html' else '')

    @property
    def is_local_move(self) -> bool:
        "The file only changes its place on disk, nothing is downloaded."
        return bool(self.file.moved and self._previous.current_path)

    @classmethod
    def gen_path(cls, storage_path: str, course: Course, file: File) -> str:
        """
        Generate the directory path where a file should be stored.
        Reads the storage folder to reuse existing folders whose long names were cut at another place.
        """
        course_name = course.fullname
        if course.overwrite_name_with is not None:
            course_name = course.overwrite_name_with

        return reuse_folders_cut_longer(
            storage_path,
            cls._gen_path_from_names(storage_path, course_name, course, file),
            course.naming,
            names_cleaned_twice=[course_name, *file.content_filepath.split('/')],
        )

    @staticmethod
    def _gen_path_from_names(storage_path: str, course_name: str, course: Course, file: File) -> str:
        # TODO: Move this out of the downloader
        # if a flat path is requested
        if not course.create_directory_structure:
            return course.naming.flat_path_of_file(storage_path, course_name, file.content_filepath)

        if has_own_folder(file):
            return course.naming.path_of_file_in_module(
                storage_path, course_name, file.section_path, file.module_name, file.content_filepath
            )
        return course.naming.path_of_file(storage_path, course_name, file.section_path, file.content_filepath)

    def add_token_to_url(self, url: str) -> str:
        """
        Adds the Moodle token to a URL
        @param url: The URL to that the token should be added.
        @return: The URL with the token.
        """
        url_parts = list(urlparse.urlparse(url))
        query = dict(urlparse.parse_qsl(url_parts[4]))
        query.update({'token': self.opts.token})
        url_parts[4] = urlparse.urlencode(query)
        return urlparse.urlunparse(url_parts)

    def create_target_file(self, target_path: str) -> str:
        """
        Rename target_path if necessary to a unused filename and touch the target_path
        @return: Path to the touched target file
        """
        target_path = self._take_path_of_unfinished_file(target_path) or self._find_unused_path(target_path)
        PT.touch_file(target_path)
        self._created_files.add(target_path)
        self._stored_paths.new_paths.add(target_path)
        return target_path

    def _find_unused_path(self, wanted_path: str) -> str:
        old_file = self.file.old_file
        if old_file is None or not self.file.gets_another_place:
            return PT.get_unused_file_path(wanted_path)
        return PT.get_unused_file_path(
            wanted_path, lambda path: self._stored_paths.is_path_of_other_file(path, old_file)
        )

    def _take_path_of_unfinished_file(self, wanted_path: str) -> str | None:
        """
        @return: None if no ended run can have left a file there. Otherwise a temporary path, because only the complete
            new version can tell whether the file is unfinished. An empty one is replaced at once.
        """
        path = PT.get_path_as_saved(wanted_path)
        number = 0
        paths = self._stored_paths
        paths_of_others = {*paths.first_paths.values()} - {self._first_path} | paths.new_paths
        while self._first_path and (path in paths_of_others or paths.is_stored(path)):
            number += 1
            path = PT.get_numbered_path(wanted_path, number)
        if not self._first_path or not os.path.isfile(path) or os.path.islink(path):
            return None
        if os.path.getsize(path) > 0:
            # The same in each run, so a run that ends here too leaves nothing else.
            name = f'.moodle-dl-{self.file.old_file.file_id}-{len(self._wanted_paths)}'
            temporary_path = str(Path(path).with_name(name))
            self._wanted_paths[temporary_path] = path
            path = temporary_path
        PT.remove_file(path)
        return path

    async def _replace_unfinished_files(self) -> None:
        "A file is replaced only if its whole content is the start of the new one, so nothing of the student is lost."
        for path, wanted_path in self._wanted_paths.items():
            if path not in self._created_files:
                continue
            if os.path.lexists(wanted_path) and not await finish_in_thread(_is_start_of, wanted_path, path):
                wanted_path = self._find_unused_path(wanted_path)
            os.replace(path, wanted_path)
            self._created_files ^= {path, wanted_path}
            if self.file.saved_to == path:
                self.file.saved_to = wanted_path

    def _remove_created_file(self, path: str):
        "Remove a file this task created. Afterwards another task can use the path, so it is no longer ours."
        if path in self._created_files:
            self._created_files.remove(path)
            PT.remove_file(path)

    def _remove_unfinished_files(self) -> None:
        for path in list(self._created_files):
            try:
                self._remove_created_file(path)
            except OSError as err:
                logging.warning('[%d] The unfinished file %r could not be removed: %s', self.task_id, path, err)

        for path in reversed(self._created_folders):
            try:
                # Fails if there are also files of the student or of another task.
                os.rmdir(path)
            except OSError as err:
                logging.warning('[%d] The folder %r stays: %s', self.task_id, path, err)
        self._created_folders.clear()

    def _withdraw_new_version(self) -> None:
        "The new version did not arrive, so the old one gets its name back."
        self._remove_unfinished_files()
        self._restore_renamed_file()
        if self.file.replaces_error_answer:
            self._report_that_error_answer_stays()

    def _report_that_error_answer_stays(self) -> None:
        path = self.file.old_file.saved_to
        if os.path.isfile(path) and not is_saved_error_answer(path):
            # An unfinished file that could not be removed. With a report, the next run would take it for a file of the
            # student.
            return
        self._report_after_failure(DlEvent.ERROR_ANSWER_STAYS)

    def _restore_renamed_file(self) -> None:
        "The new version did not arrive."
        if self._path_before_rename == '':
            return
        if os.path.exists(self._path_before_rename):
            # Another task took the name.
            logging.info('[%d] The old file is now %r', self.task_id, self.file.old_file.saved_to)
        else:
            try:
                self._rename_old_version(self._path_before_rename)
                return
            except Exception as err:
                logging.warning('[%d] %r could not get its name back: %s', self.task_id, self._path_before_rename, err)
        if self.file.replaces_error_answer:
            self._report_after_failure(DlEvent.OLD_FILE_RENAMED)

    def _rename_old_version(self, new_path: str, first_path: str | None = None) -> None:
        """
        @param first_path: Is remembered until the new version is stored. None if the file gets it back.
        @raise Exception: The file keeps its name, on disk and in the database
        """
        old_file = self.file.old_file
        path = old_file.saved_to
        shutil.move(path, new_path)
        old_file.saved_to = new_path
        try:
            # The repair of a saved error message starts again from its first path.
            if not self.file.replaces_error_answer:
                self.callback(DlEvent.OLD_FILE_RENAMED, self, first_path=first_path)
        except Exception:
            shutil.move(new_path, path)
            old_file.saved_to = path
            raise

    def _report_after_failure(self, event: DlEvent) -> None:
        try:
            self.callback(event, self)
        except Exception as err:
            # The failure of the download must still be reported.
            logging.error('[%d] The state of the old file could not be stored: %s', self.task_id, err)

    def rename_old_file(self) -> None:
        "Try to rename an existing modified file. Add the extension '_old' to the filename if possible."
        old_path = self._previous.current_path
        if self._previous.is_shared or not os.path.isfile(old_path):
            return

        if self._first_path:
            self._path_before_rename = self._first_path
            return

        logging.debug('[%d] Renaming old file', self.task_id)

        new_path = PT.get_unused_path_of_old_version(
            str(Path(self.destination) / self._name_after_move(old_path))
            if self.file.has_renamed_activity
            else old_path
        )

        self._path_before_rename = old_path
        try:
            self._rename_old_version(new_path, first_path=old_path)
        except Exception as err:
            if self.file.old_file.saved_to == old_path:
                self._path_before_rename = ''
            logging.warning('[%d] Failed to rename old file %r to %r: %s', self.task_id, old_path, new_path, err)

    class YtLogger:
        "logger for yt-dlp"

        def __init__(self, task):
            self.task = task
            self.task_id = task.task_id

        def clean_msg(self, msg: str) -> str:
            msg = msg.replace('\n', '')
            msg = msg.replace('\r', '')
            msg = msg.replace('\033[K', '')
            msg = msg.replace('\033[0;31m', '')
            msg = msg.replace('\033[0m', '')

            return msg

        def debug(self, msg):
            if msg.find('ETA') >= 0:
                return
            msg = self.clean_msg(msg)
            logging.debug('[%d] yt-dlp Debug: %s', self.task_id, msg)

        def warning(self, msg):
            msg = self.clean_msg(msg)
            if (msg.find('Falling back on generic information extractor')) >= 0 or (
                msg.find('Forcing generic information extractor') >= 0
            ):
                self.task.status.yt_dlp_used_generic_extractor = True
                logging.debug('[%d] yt-dlp Warning: %s', self.task_id, msg)
                return
            if msg.find('Requested formats are incompatible for merge') >= 0:
                logging.debug('[%d] yt-dlp Warning: %s', self.task_id, msg)
                return
            logging.warning('[%d] yt-dlp Warning: %s', self.task_id, msg)

        def error(self, msg):
            msg = self.clean_msg(msg)
            if msg.find('Unsupported URL') >= 0:
                logging.debug('[%d] yt-dlp Error: %s', self.task_id, msg)
                return
            if msg.find('no suitable InfoExtractor') >= 0:
                logging.debug('[%d] yt-dlp Error: %s', self.task_id, msg)
                return
            # This is a critical error, with high probability the link can be downloaded at a later time.
            logging.error('[%d] yt-dlp Error: %s', self.task_id, msg)
            self.task.status.yt_dlp_failed_with_error = True

    def _end_skipped_video(self) -> None:
        if self.status.skip_requested:
            self.status.yt_dlp_was_skipped = True
            raise DownloadCancelled

    def yt_hook(self, data: dict):
        """
        @param data: a dictionary with the entries
            * status: One of "downloading", "error", or "finished". Check this first and ignore unknown values.
            * info_dict: The extracted info_dict

            If status is one of "downloading", or "finished", the following properties may also be present:
            * filename: The final filename (always present)
            * tmpfilename: The filename we're currently writing to
            * downloaded_bytes: Bytes on disk
            * total_bytes: Size of the whole file, None if unknown
            * total_bytes_estimate: Guess of the eventual file size, None if unavailable.
            * elapsed: The number of seconds since download started.
            * eta: The estimated time in seconds, None if unknown
            * speed: The download speed in bytes/second, None if unknown
            * fragment_index: The counter of the currently downloaded video fragment.
            * fragment_count: The number of fragments (= individual files that will be merged)

            Progress hooks are guaranteed to be called at least once
            (with status "finished") if the download is successful.
        """
        if data['status'] == 'error':
            return
        if data['status'] == 'downloading':
            self._end_skipped_video()

        tmp_file_name = data.get('tmpfilename')
        if tmp_file_name is None or tmp_file_name == '':
            # for some unknown reason sometimes the filename is missing
            return
        content_length = data.get('total_bytes', 0) or 0
        if content_length <= 0:
            total_bytes_estimate = data.get('total_bytes_estimate', 0) or 0
            content_length = total_bytes_estimate
        bytes_received_total = data.get('downloaded_bytes', 0) or 0

        self.status.yt_dlp_current_file = tmp_file_name
        self.report_yt_dlp_content_length(content_length, tmp_file_name)
        self.report_yt_dlp_received_bytes(bytes_received_total, tmp_file_name)

    def report_yt_dlp_content_length(self, content_length: int, file_name: str):
        if file_name not in self.status.yt_dlp_total_size_per_file:
            self.status.yt_dlp_total_size_per_file[file_name] = content_length
            self.status.external_total_size += content_length
            self.callback(DlEvent.TOTAL_SIZE, self, content_length=content_length)
            return
        old_content_length = self.status.yt_dlp_total_size_per_file[file_name]
        if old_content_length != content_length:
            content_length_diff = content_length - old_content_length
            self.status.external_total_size += content_length_diff
            self.callback(DlEvent.TOTAL_SIZE_UPDATE, self, content_length_diff=content_length_diff)
            self.status.yt_dlp_total_size_per_file[file_name] = content_length

    def report_yt_dlp_received_bytes(self, bytes_received_total: int, file_name: str):
        if file_name not in self.status.yt_dlp_bytes_downloaded_per_file:
            self.status.yt_dlp_bytes_downloaded_per_file[file_name] = bytes_received_total
            self.status.bytes_downloaded += bytes_received_total
            self.callback(DlEvent.RECEIVED, self, bytes_received=bytes_received_total)
            return
        old_bytes_downloaded = self.status.yt_dlp_bytes_downloaded_per_file[file_name]
        bytes_received = bytes_received_total - old_bytes_downloaded
        if bytes_received > 0:
            self.status.yt_dlp_bytes_downloaded_per_file[file_name] = bytes_received_total
            self.status.bytes_downloaded += bytes_received
            self.callback(DlEvent.RECEIVED, self, bytes_received=bytes_received)
        elif bytes_received < 0:
            logging.debug('Calculation error in report_yt_dlp_received_bytes')

    def yt_hook_after_move(self, final_filename: str):
        """
        Get called as the final step for each video file, after all postprocessors have been called.
        @param final_filename: The filename will be passed as the only argument.
        """
        rel_pos = final_filename.find(self.destination)
        if rel_pos >= 0:
            final_filename = final_filename[rel_pos:]
        # real_run() flushes only the last video of a link, and none of an activity that logs a view.
        _flush_to_disk(final_filename)
        self.file.saved_to = final_filename

    def is_blocked_for_yt_dlp(self, url: str):
        url_parsed = urlparse.urlparse(url)
        # Do not download whole YT channels
        if url_parsed.hostname.endswith('youtube.com') and url_parsed.path.startswith('/channel/'):
            return True
        return False

    def set_utime(self, last_modified_header: str = None):
        """
        Sets the last modified time of the downloaded file
        Modified time will be set based on the given last_modified value or the moodle file attribute timemodified
        Access time will always be set to now

        @param last_modified_header: The last_modified header from the Webpage. Defaults to None.
        """
        if not os.path.isfile(self.file.saved_to):
            return
        try:
            if os.stat(self.file.saved_to).st_nlink > 1:
                # All names of a file share its time, and an external program can link to a file outside its folder.
                return

            if last_modified_header is not None:
                server_modified_time = timeconvert(last_modified_header)
                if server_modified_time is not None and server_modified_time > 0:
                    os.utime(self.file.saved_to, (time.time(), server_modified_time))
                    return

            if self.file.content_timemodified is not None and self.file.content_timemodified > 0:
                os.utime(self.file.saved_to, (time.time(), self.file.content_timemodified))

        except OSError:
            logging.debug(
                '[%d] Access time and modification time of the downloaded file could not be set', self.task_id
            )

    async def get_head_infos(self, dl_url: str) -> HeadInfo:
        """
        Do a Head request to collect some information about the URL
        @return: If download should be aborted then None; else HeadInfo
        """
        async with self._open_session() as session:
            try:
                # Some servers wrongly send the content too, which must not arrive as the answer to the next request.
                async with session.request(
                    "HEAD", dl_url, on_new_connection=True, headers=self.RQ_HEADER, timeout=20, raise_for_status=True
                ) as resp:
                    if resp.url != dl_url:
                        if resp.history and len(resp.history) > 0:
                            logging.debug('[%d] URL was %s time(s) redirected', self.task_id, len(resp.history))
                        else:
                            logging.debug('[%d] URL has changed after information retrieval', self.task_id)

                    guessed_file_name = posixpath.basename(resp.url.path)
                    if "Content-Disposition" in resp.headers.keys():
                        # Exp: Content-Disposition: attachment; filename="filename.jpg"
                        found_names = re.findall("filename=(.+)", resp.headers["Content-Disposition"])
                        if len(found_names) > 0:
                            guessed_file_name = unquote(found_names[0])

                    return HeadInfo(
                        # Exp: Content-Type: text/html; charset=utf-8
                        content_type=resp.headers.get('Content-Type', 'text/html').split(';')[0],
                        content_length=int(resp.headers.get('Content-Length', -1)),
                        # Exp: Last-Modified: Wed, 21 Oct 2015 07:28:00 GMT
                        last_modified=resp.headers.get('Last-Modified', None),
                        final_url=str(resp.url),
                        guessed_file_name=guessed_file_name,
                        host=resp.url.host,
                    )

            except aiohttp.InvalidURL:
                # don't download urls like 'mailto:name@provider.com'
                logging.debug(
                    '[%d] Download of the external file was canceled because the URL has an invalid format',
                    self.task_id,
                )
                return None
            except aiohttp.ClientResponseError as head_err:
                # After redirects, the address that answered
                url = str(head_err.request_info.real_url)
                check_for_maintenance(url, self.opts.moodle_url, head_err.status, head_err.message)
                is_overloaded_moodle = (
                    head_err.status == 503 and find_path_on_moodle(url, self.opts.moodle_url) is not None
                )
                if head_err.status in self.RETRYABLE_STATUSES or is_overloaded_moodle:
                    logging.warning(
                        '[%d] Head request failed with status: %s %s', self.task_id, head_err.status, head_err.message
                    )
                    raise head_err from None

                logging.warning(
                    '[%d] Download of the external file was canceled because of HTTP error: %s %s',
                    self.task_id,
                    head_err.status,
                    head_err.message,
                )
                return None

            except (aiohttp.ClientError, OSError, ValueError, ContentRangeError) as head_err:
                logging.warning('[%d] Head request for external file failed with unexpected error', self.task_id)
                raise head_err from None

    def _create_youtube_dl(self, before_first_request: Callable[[], None] = lambda: None) -> GuardedYoutubeDL:
        if problem := problem_of_yt_dlp_options(self.opts.yt_dlp_options):
            raise ValueError(problem)
        # We try to limit the filename to < 250 chars
        if self.file.content_type == 'description-url':
            filename_template = '%(title).180B (%(id).32B).%(ext)s'
        else:
            filename_template = (
                self.course.naming.truncate(self.filename, is_file=True, max_length=90)
                + ' - %(title).90B (%(id).32B).%(ext)s'
            )
        output_template = str(Path(self.destination) / filename_template)

        ydl_opts = {
            'logger': self.YtLogger(self),
            'progress_hooks': [self.yt_hook],
            'post_hooks': [self.yt_hook_after_move],
            'outtmpl': output_template,
            'nocheckcertificate': self.opts.global_opts.skip_cert_verify,
            'retries': 10,
            'fragment_retries': 10,
            'ignoreerrors': True,
            'addmetadata': True,
            'restrictfilenames': self.course.naming.restricted,
        }

        ydl_opts.update(self.opts.yt_dlp_options)

        if self.opts.cookies_text is not None:
            ydl_opts.update({'cookiefile': StringIO(self.opts.cookies_text)})

        ydl = GuardedYoutubeDL(
            with_paths_of_tools(ydl_opts),
            self._page_guard(sends_cookies_to=lambda url: ydl.cookiejar.get_cookie_header(url) is not None),
            check_skip=self._end_skipped_video,
            before_first_request=before_first_request,
        )
        add_additional_extractors(ydl)

        return ydl

    def _video_passwords_of(self, host: str | None) -> list[str | None]:
        "At least one entry. None stands for a try without a password."
        passwords = self.opts.video_passwords.get(host, [None])
        if not isinstance(passwords, list):
            passwords = [passwords]
        return passwords or [None]

    async def _run_yt_dlp(self, ydl: GuardedYoutubeDL, dl_url: str, password: str | None) -> bool:
        "Run yt-dlp once and return whether it succeeded. yt_hook_after_move sets the path of each finished file."
        if password is not None:
            # We allow to set videopassword via yt_dlp_options, so do not overwrite it with None
            ydl.params['videopassword'] = password

        # We restart yt-dlp, so we need to reset the return code
        self.status.yt_dlp_failed_with_error = False
        self.status.yt_dlp_used_generic_extractor = False
        self.status.yt_dlp_was_skipped = False
        ydl._download_retcode = 0  # pylint: disable=protected-access
        try:
            return_code = await finish_in_thread(
                ydl.download, dl_url, executor=self.thread_pool, request_end=self.request_skip
            )
            is_successful = return_code == 0
        except DownloadCancelled:
            raise DownloadSkippedError() from None
        except Exception as yt_err:
            logging.error('[%d] yt-dlp failed! Error: %s', self.task_id, yt_err)
            self.status.yt_dlp_failed_with_error = True
            return False
        # With break_per_url in its options, yt-dlp reports a success.
        if self.status.yt_dlp_was_skipped:
            raise DownloadSkippedError()
        return is_successful

    async def download_using_yt_dlp(self, dl_url: str, infos: HeadInfo):
        """
        @return: False if the page should be downloaded anyway; True if yt-dlp has processed the URL and we are done
        """
        ydl = self._create_youtube_dl()
        for password in self._video_passwords_of(infos.host):
            async with self._free_thread():
                is_successful = await self._run_yt_dlp(ydl, dl_url, password)
            if is_successful:
                if self.file.module_name == 'index_mod-page':
                    # We want to download legacy moodle pages
                    return False
                # yt-dlp has an extractor for this URL so we do not want to download the URL extra
                # only if yt-dlp used a generic extractor
                return not self.status.yt_dlp_used_generic_extractor

        # If we want we could save ydl.cookiejar (Also the cookiejar of moodle-dl)

        if self.status.yt_dlp_failed_with_error and not self.opts.global_opts.ignore_ytdl_errors:
            raise VideoDownloadError(
                'yt-dlp could not download the URL.'
                + ' You can ignore this error by running `moodle-dl --ignore-ytdl-errors` once.'
            )

        # We want to download the URL because yt-dlp has no extractor for it
        return False

    async def download_using_external_downloader(self, dl_url: str, external_dl_cmd: str):
        logging.debug('[%d] Using an external program for %s', self.task_id, dl_url)
        program = ExternalProgram(
            external_dl_cmd, dl_url, self.course.naming, _TaskLog(logging.getLogger(), {'task_id': self.task_id})
        )
        async with (
            self._free_thread(),
            program.run_in_new_folder(self.destination, self.thread_pool, lambda: self.status.skip_requested) as result,
        ):
            await self._keep_result_of_program(result)

    async def _keep_result_of_program(self, result: ProgramResult) -> None:
        """
        Move everything to the destination. The program succeeded, so what can not be moved stays in its folder, and
        the link still counts as downloaded. The database can store one file only, the largest one.
        """
        new_paths: dict[str, str] = {}
        waiting = list(result.parts)
        for seconds in (*self.SECONDS_BETWEEN_MOVES, None):
            waiting = [name for name in waiting if not self._move_from_program(result, name, new_paths)]
            if not waiting or seconds is None:
                break
            # Windows can keep a file in use after a process has ended, for example for a virus scanner.
            await asyncio.sleep(seconds)

        if waiting:
            logging.warning(
                '[%d] %s could not be moved and stays in %r. You can move it yourself',
                self.task_id,
                ', '.join(map(repr, waiting)),
                result.folder,
            )
        if result.largest_file is not None:
            name, *path_inside = Path(result.largest_file).parts
            self.file.saved_to = str(Path(new_paths.get(name, Path(result.folder) / name), *path_inside))

    def _move_from_program(self, result: ProgramResult, name: str, new_paths: dict[str, str]) -> bool:
        path = Path(result.folder) / name
        part = result.parts[name]
        wanted_path = str(Path(self.destination) / name)
        is_folder = name in part.folders
        temporary_path = None if is_folder else self._take_path_of_unfinished_file(wanted_path)
        new_path = temporary_path or PT.get_unused_path_without_added_dot(wanted_path, is_folder)
        try:
            os.rename(path, new_path)
        except OSError as err:
            logging.debug('[%d] %r can not be moved: %s', self.task_id, str(path), err)
            return False
        new_paths[name] = new_path
        self._stored_paths.new_paths.add(new_path)
        # Noted at once, because other tasks can save files in a moved folder while the next part has to wait.
        self._created_files.update(new_path + file.removeprefix(name) for file in part.files)
        self._created_folders.extend(new_path + folder.removeprefix(name) for folder in part.folders)
        return True

    async def _download_activity_that_logs_view(self):
        """
        Download an activity the user opted in to. Its page is opened by exactly one run of yt-dlp, never by a head
        request or a second password, and the database knows about it directly before. So a skip before the first
        request does not use up the only try.
        """
        if self.opts.cookies_text is None:
            raise MissingCookiesError(self.MISSING_COOKIES)

        url = self._address_for_secrets().address
        # Empty until yt_hook_after_move reports a finished file
        self.file.saved_to = ''
        ydl = self._create_youtube_dl(before_first_request=lambda: self.callback(DlEvent.WILL_LOG_VIEW, self))
        password = self._video_passwords_of(urlparse.urlsplit(url).hostname)[0]

        async with self._free_thread():
            is_successful = await self._run_yt_dlp(ydl, url, password)
        if not is_successful:
            if self.file.saved_to == '':
                raise OpenedOnlyOnceError(f'yt-dlp could not download the activity. {RETRY_ADVICE}')
            self.callback(DlEvent.PARTLY_FINISHED, self)
            raise PartlyDownloadedActivityError(
                'yt-dlp could not download all videos of the activity. The others are kept. To try again, move them'
                f' away first. {RETRY_ADVICE}'
            )
        self.report_success()

    async def _move_old_file(self):
        "Move the file on disk and store its new path. After an error, the file is still at its old path."
        old_path = self._previous.current_path
        wanted_path = str(Path(self.destination) / self._name_after_move(old_path))
        if self._previous.is_shared or self._is_at_its_place(old_path, wanted_path):
            self.file.saved_to = old_path
            self.report_success()
            return

        logging.debug('[%d] Moving old file %r to %r', self.task_id, old_path, wanted_path)
        new_path = self._find_unused_path(wanted_path)
        self.callback(DlEvent.WILL_MOVE_OLD_FILE, self, new_path=new_path)
        try:
            os.replace(old_path, new_path)
        except OSError as err:
            if err.errno != errno.EXDEV:
                raise
            await self._move_old_file_to_another_drive(old_path, wanted_path)
        else:
            self.file.saved_to = new_path
            try:
                self.report_success()
            except Exception:
                # The database still has the old path.
                if not os.path.exists(old_path):
                    os.replace(new_path, old_path)
                raise
        if self.file.module_modname.startswith('url'):
            self._move_shortcuts_beside(old_path)

    async def _move_old_file_to_another_drive(self, old_path: str, wanted_path: str):
        self.file.saved_to = self.create_target_file(wanted_path)
        should_stop = threading.Event()
        await finish_in_thread(_copy_to_disk, old_path, self.file.saved_to, should_stop, request_end=should_stop.set)
        self.report_success()
        self._created_files.discard(self.file.saved_to)
        try:
            os.remove(old_path)
        except OSError as err:
            logging.warning('[%d] %r was copied, but the old file stays: %s', self.task_id, old_path, err)

    def _is_at_its_place(self, old_path: str, wanted_path: str) -> bool:
        "The section is not part of every path. A number that made the name unique stays."
        return is_same_folder(os.path.dirname(old_path), self.destination) and (
            self.file.old_file.content_filename == self.file.content_filename
            or _is_same_file(old_path, PT.get_path_as_saved(wanted_path))
        )

    def _name_after_move(self, old_path: str) -> str:
        if self._has_name_from_moodle():
            return self._name_from_moodle()
        old_name = os.path.basename(old_path)
        old_name_on_moodle = self._old_name_on_moodle()
        if self.file.module_modname.startswith('url') and old_name.startswith(old_name_on_moodle):
            # Without the number that made the name unique in the old folder
            return self.filename + re.sub(r'^_\d{2,}(?=\.)', '', old_name.removeprefix(old_name_on_moodle))
        return old_name

    def _old_name_on_moodle(self) -> str:
        return self.course.naming.to_valid_name(self.file.old_file.content_filename, is_file=True)

    def _move_shortcuts_beside(self, old_path: str):
        "A link can have several shortcuts and a downloaded file. The database knows only one of them."
        for link_type in self.opts.write_links:
            try:
                shortcut = self._find_shortcut_beside(old_path, link_type)
                if shortcut is not None:
                    new_path = str(Path(self.destination) / f'{self.filename}.{link_type}')
                    shutil.move(shortcut, PT.get_unused_file_path(new_path))
            except OSError as err:
                logging.warning('[%d] A shortcut beside %r could not be moved: %s', self.task_id, old_path, err)

    def _find_shortcut_beside(self, old_path: str, link_type: str) -> str | None:
        "Another link can have the same name, so the shortcut must lead to the address of this one."
        name = re.compile(re.escape(self._old_name_on_moodle()) + r'(_\d{2,})?\.' + link_type)
        template_line = next(line for line in LINK_TEMPLATES[link_type].splitlines() if '%(url)s' in line)
        address_line = template_line % {'url': self.file.content_fileurl}
        for path in sorted(Path(old_path).parent.iterdir()):
            if name.fullmatch(path.name) and path.is_file() and not self._stored_paths.is_stored(str(path)):
                if address_line in path.read_text(encoding='utf-8', errors='replace').splitlines():
                    return str(path)
        return None

    async def external_download_url(self, add_token: bool, delete_if_successful: bool, needs_moodle_cookies: bool):
        """
        Use only for "external" shortcut/URL files.
        It tests whether a URL refers to a file, that is not an HTML web page then downloads it.
        Otherwise an attempt will be made to download it using yt-dlp.

        @param add_token: Adds the ws-token to the url
        @param delete_if_successful: Deletes the tmp file if download was successful
        @param needs_moodle_cookies: For this URL moodle cookies are required
        In case of an failure an exception will be raised
        """
        url_to_download = self.file.content_fileurl
        logging.debug('[%d] Try to download external file %s', self.task_id, url_to_download)
        if add_token:
            url_to_download = self._address_with_token()
        elif needs_moodle_cookies:
            url_to_download = self._address_for_secrets().address

        if delete_if_successful:
            # If temporary file is not needed delete it as soon as possible
            self._remove_created_file(self.file.saved_to)

        if needs_moodle_cookies and self.opts.cookies_text is None:
            # Without Moodle cookies we should not continue
            # We assume that there are Moodle cookies in the cookie file, if one exists.
            # TODO: Perhaps explicitly check if Moodle cookies are set
            raise MissingCookiesError(self.MISSING_COOKIES)

        try:
            infos = await self._skippable.wait_for(self.get_head_infos(url_to_download))
        except MoodlePageRefusedError as err:
            # Like a broken link: there is nothing to download, and a later run would not change that.
            logging.warning('[%d] Link in %r skipped: %s', self.task_id, self.file.module_name, err)
            return
        if infos is None:
            # Head request failed but we declare it as success (because URL is broken)
            return
        check_address_of_answer(url_to_download, infos.final_url, self.opts.moodle_url)

        # Every user of the computer can see the arguments of a program, so none gets a URL with the token. Without
        # the cookies it would only get the login page.
        if infos.is_html and not add_token and not needs_moodle_cookies:
            external_dl_cmd = find_command(self.opts.external_file_downloaders, infos.host)
        else:
            external_dl_cmd = None
        if external_dl_cmd is not None:
            await self.download_using_external_downloader(
                dl_url=url_to_download,
                external_dl_cmd=external_dl_cmd,
            )
            return
        if infos.is_html and not self.is_blocked_for_yt_dlp(url_to_download):
            yt_dlp_processed = await self.download_using_yt_dlp(
                dl_url=url_to_download,
                infos=infos,
            )
            if yt_dlp_processed:
                return

        logging.debug('[%d] Downloading URL directly', self.task_id)

        # Generate file name for external file
        new_name, new_extension = os.path.splitext(infos.guessed_file_name)
        if new_extension == '' or infos.is_html:
            new_extension = '.html'

        if self.file.content_type == 'description-url' and new_name != '':
            self.filename = new_name + new_extension

        _old_name, old_extension = os.path.splitext(self.filename)
        if old_extension != new_extension:
            self.filename = self.filename + new_extension

        self.set_path(True)

        await self.download_url(url_to_download, self.file.saved_to, on_new_connection=True)

    def is_filtered_external_domain(self):
        """
        Filter external linked files.
        Check if the domain of the download link is on the blacklist or is not on the whitelist.

        @return: True if the domain is filtered.
        """

        domain = urlparse.urlparse(self.file.content_fileurl).hostname

        if domain is None or domain == '':
            return True

        in_blacklist = False
        for entry in self.opts.download_domains_blacklist:
            if domain == entry or domain.endswith('.' + entry):
                in_blacklist = True
                break

        in_whitelist = len(self.opts.download_domains_whitelist) == 0
        for entry in self.opts.download_domains_whitelist:
            if domain == entry or domain.endswith('.' + entry):
                in_whitelist = True
                break

        return not in_whitelist or in_blacklist

    async def create_shortcut(self):
        "Create a Shortcut to a URL"
        logging.debug('[%d] Creating a shortcut', self.task_id)
        self._remove_created_file(self.file.saved_to)
        for link_type, should_write in self.opts.write_links.items():
            if should_write:
                self.set_path(True, link_type)
                async with open_in_thread(
                    self.file.saved_to, 'w', encoding='utf-8', newline='\r\n' if link_type == 'url' else '\n'
                ) as shortcut:
                    template_vars = {'url': self.file.content_fileurl}
                    if link_type == 'desktop':
                        path = self._wanted_paths.get(self.file.saved_to, self.file.saved_to)
                        template_vars['filename'] = path[: -(len(link_type) + 1)]
                    await finish_in_thread(shortcut.write, LINK_TEMPLATES[link_type] % template_vars)

    def set_path(self, ignore_attributes: bool = False, force_file_extension=None):
        """Set the path where a file should be created. The file type is used to set the needed file extension.
        An empty target file is created which may need to be cleaned up.

        @param ignore_attributes: If the file attributes should be ignored.
        """
        if self.file.content_type == 'description' and not ignore_attributes:
            self.file.saved_to = str(Path(self.destination) / (self.filename + '.md'))

        elif self.file.content_type == 'html' and not ignore_attributes:
            self.file.saved_to = str(Path(self.destination) / (self.filename + '.html'))

        elif force_file_extension is not None:
            self.file.saved_to = str(Path(self.destination) / (self.filename + f'.{force_file_extension}'))

        else:  # normal path
            self.file.saved_to = str(Path(self.destination) / self.filename)

        self.file.saved_to = self.create_target_file(self.file.saved_to)

    async def create_description(self):
        "Create a description file"
        logging.debug('[%d] Creating a description file', self.task_id)

        md_content = ''
        if self.file.text_content is not None:
            md_content = convert_description_to_markdown(self.file.text_content)
            # we could run html.unescape() over to_save, but this could destroy the md file

        if md_content == '':
            logging.debug('[%d] Remove target file because description file would be empty', self.task_id)
            self._remove_created_file(self.file.saved_to)
            return

        await self._write_text_unchanged(md_content)

    async def create_html_file(self):
        "Create a HTML file"
        logging.debug('[%d] Creating a html file', self.task_id)

        html_content = ''
        if self.file.html_content is not None:
            html_content = self.file.html_content

        if html_content == '':
            logging.debug('[%d] Remove target file because html file would be empty', self.task_id)
            self._remove_created_file(self.file.saved_to)
            return

        await self._write_text_unchanged(html_content)

    async def _write_text_unchanged(self, text: str) -> None:
        # Without newline='' Windows writes every \r\n as \r\r\n.
        async with open_in_thread(self.file.saved_to, 'w', encoding='utf-8', newline='') as text_file:
            await finish_in_thread(text_file.write, text)

    async def create_data_url_file(self):
        url_to_download = self.file.content_fileurl
        logging.debug('[%d] Creating a Data-URL file', self.task_id)
        self._remove_created_file(self.file.saved_to)
        self.set_path(True)
        with urllib.request.urlopen(url_to_download) as response:
            data = response.read()

        async with open_in_thread(self.file.saved_to, 'wb') as target_file:
            await finish_in_thread(target_file.write, data)

    async def _download_page_with_token(self) -> None:
        await self.external_download_url(add_token=True, delete_if_successful=True, needs_moodle_cookies=False)

    async def _download_page_with_cookies(self) -> None:
        await self.external_download_url(add_token=False, delete_if_successful=True, needs_moodle_cookies=True)

    async def _save_link(self) -> None:
        "Create a shortcut and maybe download what it leads to"
        await self.create_shortcut()
        if not self.opts.download_linked_files or self.is_filtered_external_domain():
            return
        shortcut = self.file.saved_to
        try:
            await self.external_download_url(add_token=False, delete_if_successful=False, needs_moodle_cookies=False)
        except MoodleErrorAnswer as err:
            if not err.is_lasting_without_token:
                raise
            logging.warning('[%d] Link in %r skipped: %s', self.task_id, self.file.module_name, err.reason)
            if self.file.saved_to != shortcut:
                self._remove_created_file(self.file.saved_to)
                self.file.saved_to = shortcut

    async def _download_moodle_file(self):
        logging.debug('[%d] Downloading %s', self.task_id, self.file.content_fileurl)
        url = self._address_with_token()
        is_embedded = self.file.content_type == EMBEDDED_FILE_TYPE
        try:
            await self.download_url(
                url,
                self.file.saved_to,
                max_size=self.opts.max_file_size if is_embedded else 0,
                on_new_connection=self._listed_size == 0,
            )
        except (MoodleErrorAnswer, aiohttp.ClientResponseError) as err:
            is_missing = err.says_file_is_not_there if isinstance(err, MoodleErrorAnswer) else err.status == 404
            if not is_missing or not (is_embedded or self.file.may_be_gone):
                raise
            raise FileNotAvailableError('Moodle does not have it') from None

    def _give_up_quietly(self, reason: 'FileNotAvailableError'):
        "A text can name a file that does not exist. Reporting it as a failure in every run would help nobody."
        logging.info('[%d] Skipped %r in %r: %s', self.task_id, self.filename, self.file.module_name, reason)
        self._withdraw_new_version()
        self.file.saved_to = ''
        self.status.state = TaskState.NOT_AVAILABLE
        self.callback(DlEvent.NOT_AVAILABLE, self)

    async def run(self):
        if self.status.state != TaskState.INIT:
            logging.debug('[%d] Task was already started', self.task_id)
            return
        if self.status.skip_requested:
            logging.info('[%d] Task skipped by user', self.task_id)
            self.report_failure()
            return
        self.status.state = TaskState.STARTED
        self.status.started_at = time.monotonic()

        await self.real_run()

    def _get_download_method(self) -> Callable[[], Awaitable[None]]:
        is_data_url = str(self.file.content_fileurl).startswith('data:')
        if self.file.content_type == 'description':
            return self.create_description
        if self.file.content_type == 'html':
            return self.create_html_file
        if self.file.module_modname.startswith('index_mod'):
            return self._download_page_with_token
        if self.file.module_modname.startswith('cookie_mod'):
            return self._download_page_with_cookies
        if self.file.module_modname.startswith('url') and not is_data_url:
            return self._save_link
        if is_data_url:
            return self.create_data_url_file
        return self._download_moodle_file

    @property
    def sends_token(self) -> bool:
        return not self.is_local_move and self._get_download_method() in (
            self._download_page_with_token,
            self._download_moodle_file,
        )

    @property
    def _listed_size(self) -> int:
        "What Moodle tells about the file, 0 if it is not known"
        size = self.file.content_filesize
        return size if isinstance(size, int) and size > 0 else 0

    async def real_run(self) -> None:
        try:
            logging.debug('[%d] Starting Task: %s', self.task_id, self)
            if self._previous.has_to_wait:
                raise FileNotFoundError(
                    f'{self.file.old_file.saved_to} can not be found now, so the file waits. Is its drive connected?'
                    ' If you have deleted your files, get them back with "Download again" under "Missing files" or'
                    ' with --manage-database.'
                )

            PT.make_dirs(self.destination)

            if self.is_local_move:
                await self._move_old_file()
                return

            if self.file.view_logging_mod is not None:
                if self.file.moved:
                    raise OpenedOnlyOnceError(f'The file of the activity is gone. {RETRY_ADVICE}')
                await self._download_activity_that_logs_view()
                return

            if self.status.refusal_of_all_files is not None and self.sends_token:
                # Otherwise the traceback gets longer with each task that raises it.
                raise self.status.refusal_of_all_files.with_traceback(None)

            if self.file.replaces_error_answer:
                self.callback(DlEvent.WILL_REPLACE_ERROR_ANSWER, self)

            # If file was modified try rename the old file, before create new one
            if self.file.modified:
                self.rename_old_file()

            # Create an empty destination file
            self.set_path()
            logging.debug('[%d] Starting downloading of: %s', self.task_id, self.file.saved_to)

            await self._get_download_method()()

            logging.debug('[%d] Download finished', self.task_id)
            await finish_in_thread(_flush_to_disk, self.file.saved_to)
            await self._replace_unfinished_files()
            self.set_utime()
            self.report_success()
        except FileNotAvailableError as reason:
            self._give_up_quietly(reason)
        except asyncio.CancelledError:
            self._withdraw_new_version()
            raise
        except Exception as dl_err:
            self.status.error = dl_err

            # The download service logs these errors once for all files.
            is_logged_later = dl_err is self.status.refusal_of_all_files or (
                isinstance(dl_err, MoodleErrorAnswer) and dl_err.concerns_all_files
            )
            if isinstance(dl_err, DownloadSkippedError):
                logging.info('[%d] Download of %r skipped by user', self.task_id, self.filename)
            else:
                logging.log(
                    logging.INFO if is_logged_later else logging.ERROR,
                    '[%d] Error while trying to download file %r: %s',
                    self.task_id,
                    self.filename,
                    describe_error_with_type(dl_err),
                )

            if os.path.isfile(self.file.saved_to):
                file_size = 0
                try:
                    file_size = os.path.getsize(self.file.saved_to)
                except OSError:
                    pass
                logging.debug(
                    '[%d] file size: %d; downloaded: %d',
                    self.task_id,
                    file_size,
                    self.status.bytes_downloaded,
                )

            logging.debug('[%d] %s', self.task_id, describe_traceback(dl_err))

            # TODO: Do this in the error handlers of download functions
            # TODO: See download_url; remove only if not recoverable
            self._withdraw_new_version()
            self.report_received_bytes(-self.status.bytes_downloaded)
            self.report_failure()

    def get_cookie_jar(self) -> aiohttp.CookieJar | None:
        # TODO: Since we currently do not modify the cookieJar we could just use a deep copied instance.
        if self.opts.cookies_text is not None:
            cookie_jar = MoodleDLCookieJar(StringIO(self.opts.cookies_text))
            cookie_jar.load(ignore_discard=True, ignore_expires=True)
            return convert_to_aiohttp_cookie_jar(cookie_jar)
        return None

    def _page_guard(self, sends_cookies_to: Callable[[str], bool]) -> MoodlePageGuard:
        mod = self.file.view_logging_mod
        return MoodlePageGuard(
            self.opts.moodle_url,
            sends_cookies_to,
            mod if mod in self.opts.view_logging_mods else None,
            self._token_guard(),
        )

    def _token_guard(self) -> TokenGuard:
        "A Moodle with several names can list its files under another one than the saved."
        sites = [self.opts.moodle_url]
        allowed_server = ''
        if self.sends_token:
            target = self._address_for_secrets()
            allowed_server = target.allowed_server
            parts = urlparse.urlparse(target.address)
            if parts.netloc and not allowed_server:
                sites.append(MoodleURL(parts.scheme == 'http', parts.netloc, '/'))
        return TokenGuard(self.opts.token, sites, allowed_server)

    def _address_for_secrets(self) -> AddressForSecrets:
        "@raise UnencryptedFileError: Neither the token nor the cookies may go there."
        allowed_servers = self.opts.servers_allowed_without_encryption if self.sends_token else None
        return find_address_for_secrets(str(self.file.content_fileurl), self.opts.moodle_url, allowed_servers)

    def _address_with_token(self) -> str:
        "Call it directly before the address is asked for."
        target = self._address_for_secrets()
        if target.allowed_server:
            self.callback(DlEvent.SENDS_TOKEN_UNENCRYPTED, self, server=target.allowed_server)
        return self.add_token_to_url(target.address)

    def _open_session(self) -> contextlib.AbstractAsyncContextManager[HttpSession]:
        cookie_jar = self.get_cookie_jar()

        def sends_cookies_to(url: str) -> bool:
            return cookie_jar is not None and bool(cookie_jar.filter_cookies(URL(url)))

        return self._connections.open_session(cookie_jar, [trace_config_of_guard(self._page_guard(sends_cookies_to))])

    async def check_range_download_opt(self, url: str, session: HttpSession) -> bool:
        try:
            headers = self.RQ_HEADER.copy()
            headers['Range'] = 'bytes=0-4'
            async with session.request("GET", url, headers=headers) as resp:
                return resp.headers.get('Content-Range') is not None and resp.status == 206
        except Exception as err:
            logging.debug("Failed to check if download can be continued on fail: %s", err)
        return False

    def report_success(self):
        self.file.time_stamp = int(time.time())
        self.status.state = TaskState.FINISHED
        self.callback(DlEvent.FINISHED, self)
        if self.moved_file is not None:
            self._stored_paths.note_stored_move(self.file.old_file)

    def report_failure(self):
        self.status.state = TaskState.FAILED
        self.callback(DlEvent.FAILED, self)

    def report_received_bytes(self, bytes_received: int):
        self.status.bytes_downloaded += bytes_received
        self.callback(DlEvent.RECEIVED, self, bytes_received=bytes_received)

    def report_content_length(self, content_length: int, save_in_status: bool = True):
        if content_length is not None and content_length != 0:
            if self.file.content_filesize is None or self.file.content_filesize <= 0:
                if save_in_status:
                    self.status.external_total_size = content_length
                self.callback(DlEvent.TOTAL_SIZE, self, content_length=content_length)

    async def download_url(
        self, dl_url: str, dest_path: str, timeout: int = None, max_size: int = 0, on_new_connection: bool = False
    ):
        """
        @param max_size: Raise FileNotAvailableError if the server announces this many bytes or more, 0 for no limit
        @param on_new_connection: If nothing else can tell whether the answer belongs to this file
        """
        total_bytes_received = 0
        done_tries = 0
        can_continue_on_fail = False
        first_headers = {}
        is_surely_this_file = False
        file_obj = None
        headers = self.RQ_HEADER.copy()
        with Timer() as watch:
            # Closes the file on every way out, because Windows does not delete an open file.
            async with self._open_session() as session, contextlib.AsyncExitStack() as open_files:
                while done_tries < self.MAX_DL_RETRIES:
                    try:
                        if done_tries > 0:
                            logging.debug(
                                '[%d] Start downloading (Try %d of %d)',
                                self.task_id,
                                done_tries + 1,
                                self.MAX_DL_RETRIES,
                            )

                        if done_tries > 0 and can_continue_on_fail:
                            headers['Range'] = f'bytes={total_bytes_received}-'
                        elif not can_continue_on_fail and 'Range' in headers:
                            del headers['Range']

                        request = session.request(
                            "GET",
                            dl_url,
                            on_new_connection=on_new_connection,
                            headers=headers,
                            timeout=timeout,
                        )
                        async with contextlib.AsyncExitStack() as open_answer:
                            resp = await self._skippable.wait_for(open_answer.enter_async_context(request))
                            if resp.status not in self.RETRYABLE_STATUSES:
                                await self._skippable.wait_for(check_status_of_answer(resp, self.opts.moodle_url))
                            resp.raise_for_status()
                            content_length = int(resp.headers.get("Content-Length", 0))
                            if 0 < max_size <= content_length:
                                raise FileNotAvailableError(
                                    f'{format_bytes(content_length)} are more than max_file_size allows'
                                )
                            self.report_content_length(content_length)
                            content_range = resp.headers.get("Content-Range")  # Exp: bytes 200-1000/67589

                            if resp.status not in [200, 206]:
                                logging.debug('[%d] Warning got status %s', self.task_id, resp.status)

                            if done_tries > 0 and can_continue_on_fail and not content_range and resp.status != 206:
                                raise ContentRangeError(
                                    f"[{self.task_id}] Server did not response with requested range data"
                                )
                            if total_bytes_received == 0:
                                first_headers = resp.headers
                                is_surely_this_file = (
                                    not session.used_kept_connection or content_length == self._listed_size
                                )
                            elif not self._continues_same_file(first_headers, resp.headers):
                                raise ContentRangeError(f"[{self.task_id}] Server continued with another file")

                            if file_obj is None:
                                file_obj = await open_files.enter_async_context(open_in_thread(dest_path, 'wb'))
                            chunks = resp.content.iter_chunked(self.opts.global_opts.download_chunk_size)
                            while (chunk := await self._skippable.wait_for(anext(chunks, None))) is not None:
                                if self.status.skip_requested:
                                    raise DownloadSkippedError()
                                bytes_received = len(chunk)
                                total_bytes_received += bytes_received
                                self.report_received_bytes(bytes_received)
                                if 0 < max_size <= total_bytes_received:
                                    self.report_received_bytes(-total_bytes_received)
                                    raise FileNotAvailableError('it is larger than max_file_size allows')
                                await finish_in_thread(file_obj.write, chunk)

                        if file_obj is not None and not file_obj.closed:
                            await finish_in_thread(file_obj.close)

                        if content_length >= 0 and total_bytes_received < content_length:
                            raise ContentTooShortError(
                                f'[{self.task_id}] Download incomplete: Got only {format_bytes(total_bytes_received)}'
                                + f' out of {format_bytes(content_length)} bytes',
                                dest_path,
                            )

                        check_downloaded_answer(
                            dl_url, str(resp.url), self.opts.moodle_url, resp.headers, self.file, dest_path
                        )
                        # Moodle can also change a file while it sends it, so on a new connection every size is right.
                        if session.used_kept_connection and total_bytes_received != self._listed_size:
                            session.needs_new_connection = True
                            raise OtherSizeError(f'[{self.task_id}] Got {total_bytes_received} bytes')

                        logging.debug('[%d] Successfully downloaded %s', self.task_id, dest_path)
                        break

                    except (aiohttp.ClientError, OSError, ValueError, ContentRangeError, MoodleErrorAnswer) as err:
                        is_error_answer = isinstance(err, MoodleErrorAnswer)
                        if (
                            total_bytes_received > 0
                            and not is_surely_this_file
                            and not isinstance(err, (MoodleErrorAnswer, OtherSizeError))
                        ):
                            session.needs_new_connection = True
                            reason = describe_error_with_type(err)
                            err = OtherSizeError(f'[{self.task_id}] Maybe another file: {reason}')
                        is_final_error = (
                            is_error_answer and (not err.can_pass_in_seconds or self._is_moodle_overloaded())
                        ) or (
                            isinstance(err, aiohttp.ClientResponseError)
                            and err.status not in self.RETRYABLE_STATUSES_OF_DOWNLOADS
                        )
                        if is_error_answer:
                            # What arrived is not the start of the file.
                            can_continue_on_fail = False
                        elif done_tries == 0 and total_bytes_received > 0 and not isinstance(err, OtherSizeError):
                            can_continue_on_fail = await self._skippable.wait_for(
                                self.check_range_download_opt(dl_url, session)
                            )

                        if not isinstance(err, OtherSizeError):
                            # That happens only once, because the session uses only new connections afterwards.
                            done_tries += 1
                        if (
                            (not can_continue_on_fail and total_bytes_received > 0)
                            or isinstance(err, ContentRangeError)
                            or (done_tries >= self.MAX_DL_RETRIES)
                        ):
                            can_continue_on_fail = False
                            # Clean up failed file because we can not recover
                            if file_obj is not None and not file_obj.closed:
                                await finish_in_thread(file_obj.close)
                            file_obj = None

                            # TODO: If download can be continued and size > 0,
                            #  remember that the file started downloading, and continue downloading
                            #  on next run instead of deleting it.
                            self.report_received_bytes(-total_bytes_received)
                            total_bytes_received = 0

                        if is_final_error:
                            logging.debug('[%d] Download failed: %s', self.task_id, describe_error_with_type(err))
                            raise err from None

                        if done_tries < self.MAX_DL_RETRIES:
                            logging.debug(
                                '[%d] Download error occurred: %s', self.task_id, describe_error_with_type(err)
                            )
                            if not isinstance(err, OtherSizeError):
                                seconds = self.SECONDS_BEFORE_RETRIES[done_tries - 1] if is_error_answer else 1
                                await self._skippable.wait_for(asyncio.sleep(seconds))
                            continue

                        # No more tries
                        raise err from None
        logging.debug(
            '[%d] Download of %s finished in %s',
            self.task_id,
            format_bytes(total_bytes_received),
            format_seconds(watch.duration),
        )

    @staticmethod
    def _continues_same_file(first_headers: Mapping[str, str], headers: Mapping[str, str]) -> bool:
        "Otherwise it is for example an error message, from which the web server cuts the requested range."
        if first_headers.get('Content-Type') != headers.get('Content-Type') or has_date_of_error(headers):
            return False
        # For example `bytes 200-1000/67589`, with * instead of an unknown length
        length = headers.get('Content-Range', '').rpartition('/')[2]
        return first_headers.get('Content-Length', '0') in ('0', length) or not length.isdecimal()

    def __str__(self):
        return f'Task ({self.task_id}, {self.file}, {self.course}, {self.status})'


class _TaskLog(logging.LoggerAdapter):
    def process(self, msg, kwargs):
        return f'[{self.extra["task_id"]}] {msg}', kwargs


def _is_same_file(path: str, other_path: str) -> bool:
    "Also for two spellings of one path, on file systems that do not tell them apart."
    try:
        return os.path.samefile(path, other_path)
    except OSError:
        return False


def _is_start_of(path: str, other_path: str) -> bool:
    with open(path, 'rb') as file, open(other_path, 'rb') as other_file:
        while piece := file.read(1024 * 1024):
            if piece != other_file.read(len(piece)):
                return False
    return True


def _flush_to_disk(path: str) -> None:
    "Otherwise the database can name a file that is empty after a power failure."
    try:
        # Windows flushes only a file that is open for writing.
        file = open(path, 'r+b' if sys.platform == 'win32' else 'rb')
    except OSError:
        return
    with file:
        PT.flush_to_disk(file)


def _copy_to_disk(source: str, target: str, should_stop: threading.Event) -> None:
    "The copy is safe from a power failure, so source can be removed afterwards."
    with open(source, 'rb') as source_file, open(target, 'wb') as target_file:
        while not should_stop.is_set() and (chunk := source_file.read(1024 * 1024)):
            target_file.write(chunk)
        if should_stop.is_set():
            return
        PT.flush_to_disk(target_file)
    shutil.copystat(source, target)


class ContentRangeError(ConnectionError):
    pass


class OtherSizeError(ContentRangeError):
    "The answer can belong to another request on the same connection, if the server mixes them up."


class FileNotAvailableError(Exception):
    "There is nothing to download now. A later run tries again."
