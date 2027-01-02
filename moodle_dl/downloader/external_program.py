"""Runs a program that the user configured in external_file_downloaders."""

import asyncio
import contextlib
import logging
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any

from moodle_dl.file_naming import FileNaming
from moodle_dl.packaged_program import environment_for_other_programs
from moodle_dl.types import DownloadSkippedError
from moodle_dl.utils import PathTools as PT

URL_PLACEHOLDER = '%U'
_OPTION_NAME = 'external_file_downloaders'

_ON_WINDOWS = sys.platform == 'win32'
_POLL_SECONDS = 0.1
# The GUI waits only two seconds for cancelled downloads when it is closed.
_SECONDS_TO_END = 1
_SECONDS_FOR_LAST_OUTPUT = 1
_SECONDS_BETWEEN_LOOKS = 60
_SECONDS_BETWEEN_SILENCE_WARNINGS = 600
_MAX_LINE_LENGTH = 1000
_LAST_LINES = 20
# stat has the constant on Windows only.
_JUNCTION_TAG = 0xA0000003

_ANSI_SEQUENCE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
_CONTROL_CHARACTER = re.compile(r'[\x00-\x08\x0a-\x1f\x7f-\x9f]')

# Python shows each byte of a name that is no valid UTF-8 as a character from U+DC80 to U+DCFF.
_INVALID_CHARACTER = re.compile('[\ud800-\udfff]')


class ExternalProgramError(Exception):
    "The message is for the user and contains neither the URL nor output of the program."


@dataclass(frozen=True)
class ProgramPart:
    "A file, folder or link directly in the working folder, with all it contains. The paths start at that folder."

    files: list[str]
    # A folder comes before the folders in it.
    folders: list[str]


@dataclass(frozen=True)
class ProgramResult:
    folder: str
    parts: dict[str, ProgramPart]
    # Path below the folder, None if the program left no file. A link does not count, its target can be a foreign file.
    largest_file: str | None
    # False if the folder is gone, is only a link or can not be read. Then it is left as it is.
    is_known: bool = True


def find_command(commands: Any, host: str) -> Any:
    """
    @param commands: The option as it is in config.json
    @return: The entry of the host, None if there is none. ExternalProgram checks it.
    """
    if commands is None:
        return None
    if not isinstance(commands, dict):
        raise ExternalProgramError(f'{_OPTION_NAME} in config.json must be an object with a command for each host')
    for configured_host, command in commands.items():
        if configured_host.strip().lower() == host and command != '':
            if not isinstance(command, str):
                raise ExternalProgramError(
                    f'The entry {configured_host!r} of {_OPTION_NAME} in config.json must be a text'
                )
            return command
    return None


class ExternalProgram:
    def __init__(self, command: str, url: str, naming: FileNaming, log: logging.Logger | logging.LoggerAdapter):
        """
        @param command: As in config.json. It is split like in a shell, but no shell runs it.
        @param url: Replaces %U. It comes from a course, so it is never split and has to be a web address.
        """
        program, *arguments = _split_command(command) or ['']
        if not any(URL_PLACEHOLDER in argument for argument in arguments):
            raise ExternalProgramError(
                f'The command {program!r} in {_OPTION_NAME} needs a program and the argument %U for the URL'
            )
        url = url.strip()
        if not re.match('https?://', url, re.IGNORECASE):
            raise ExternalProgramError('Only http and https addresses are given to external programs')
        self.name = os.path.basename(program)
        self._naming = naming
        self._log = log
        self._arguments = [
            _find_program(program),
            *(argument.replace(URL_PLACEHOLDER, url) for argument in arguments),
        ]
        self._last_lines: deque[str] = deque(maxlen=_LAST_LINES)

    @contextlib.asynccontextmanager
    async def run_in_new_folder(
        self, parent_folder: str, thread_pool: ThreadPoolExecutor, is_skipped: Callable[[], bool]
    ) -> AsyncIterator[ProgramResult]:
        """
        Run the program and give what it left. The caller moves it away before the end of the block. The folder is
        deleted with all its content if something fails, else only if it is empty.
        Not based on asyncio.create_subprocess_exec, because the event loop that main() selects on Windows has none.

        @param is_skipped: Asked again and again from another thread. Once it is True, it has to stay so
        """
        folder = PT.make_path(parent_folder, f'.moodle-dl-{uuid.uuid4().hex[:8]}')
        is_cancelled = threading.Event()
        job = thread_pool.submit(self._run_in, folder, lambda: is_cancelled.is_set() or is_skipped())

        def cancel() -> None:
            is_cancelled.set()
            job.cancel()

        try:
            result = await _wait_for_thread(asyncio.wrap_future(job), cancel)
            yield result
        except BaseException:
            # In all other cases the thread of the program deletes the folder.
            if job.done() and not job.cancelled() and job.exception() is None:
                await _wait_for_thread(self._start_removing(folder, shutil.rmtree), lambda: None)
            raise
        if not result.is_known:
            return
        try:
            left_names = os.listdir(folder)
        except OSError:
            left_names = []
        if not left_names:
            # Not awaited: a cancel would find files that are moved, but not stored in the database.
            self._start_removing(folder, os.rmdir)
        elif not result.parts.keys() >= set(left_names):
            self._log.warning('The external program %r has left files in %r', self.name, folder)

    def _start_removing(self, folder: str, remove: Callable[[str], None]) -> asyncio.Future:
        return asyncio.get_running_loop().run_in_executor(None, self._remove_folder, folder, remove)

    def _run_in(self, folder: str, should_stop: Callable[[], bool]) -> ProgramResult:
        os.mkdir(folder)
        result = None
        try:
            self._run_until_end(PT.absolute_path(folder), should_stop)
            result = self._find_result(folder)
        finally:
            if result is None:
                self._remove_folder(folder, shutil.rmtree)
        return result

    def _find_result(self, folder: str) -> ProgramResult:
        "The program succeeded, so its result is not given up because the folder can not be read for a moment."
        for tries_left in reversed(range(5)):
            try:
                return _find_result(folder, self._naming, self._log)
            except (OSError, ValueError) as err:
                if tries_left == 0:
                    self._log.warning('The result stays in %r, because it can not be read: %s', folder, err)
                else:
                    time.sleep(0.2)
        return ProgramResult(folder, {}, None, is_known=False)

    def _run_until_end(self, folder: str, should_stop: Callable[[], bool]) -> None:
        if should_stop():
            raise DownloadSkippedError()
        self._log.info('Starting the external program %r', self.name)
        signs_of_life = _SignsOfLife(folder)
        next_warning = _SECONDS_BETWEEN_SILENCE_WARNINGS
        process = self._start(folder)
        reader = threading.Thread(target=self._read_output, args=(process, signs_of_life), daemon=True)
        try:
            reader.start()
            while _is_running(process):
                if should_stop():
                    raise DownloadSkippedError()
                silent_seconds = signs_of_life.silent_seconds()
                if silent_seconds < _SECONDS_BETWEEN_SILENCE_WARNINGS:
                    next_warning = _SECONDS_BETWEEN_SILENCE_WARNINGS
                elif silent_seconds >= next_warning:
                    next_warning = silent_seconds + _SECONDS_BETWEEN_SILENCE_WARNINGS
                    self._log.warning(
                        'The external program %r still runs, but for %d minutes it has written no output and changed'
                        ' nothing in its folder. The run waits for it. If it hangs, end the process %d',
                        self.name,
                        silent_seconds // 60,
                        process.pid,
                    )
        finally:
            _end_with_children(process)
            # The output ends when the last child has ended. One that has detached itself can keep it open for good.
            reader.join(_SECONDS_FOR_LAST_OUTPUT)
        if process.returncode != 0:
            if self._last_lines:
                self._log.error('Last output of %r:\n%s', self.name, '\n'.join(self._last_lines))
            raise ExternalProgramError(
                f'The external program {self.name!r} failed with exit status {process.returncode}.'
                ' The log contains its last output'
            )

    def _start(self, folder: str) -> subprocess.Popen:
        # Without a terminal a program can not wait for a password that nobody enters.
        without_terminal = (
            {'creationflags': subprocess.CREATE_NO_WINDOW} if _ON_WINDOWS else {'start_new_session': True}
        )
        try:
            return subprocess.Popen(
                self._arguments,
                cwd=folder,
                env=environment_for_other_programs(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding='utf-8',
                errors='replace',
                **without_terminal,
            )
        except (OSError, ValueError) as err:
            raise ExternalProgramError(f'The external program {self.name!r} could not be started: {err}') from err

    def _read_output(self, process: subprocess.Popen, signs_of_life: '_SignsOfLife') -> None:
        with process.stdout as output:
            while part := output.readline(_MAX_LINE_LENGTH):
                signs_of_life.note()
                line = _CONTROL_CHARACTER.sub('', _ANSI_SEQUENCE.sub('', part)).strip()
                if line:
                    self._last_lines.append(line)
                    self._log.debug('%s: %s', self.name, line)

    def _remove_folder(self, folder: str, remove: Callable[[str], None]) -> None:
        for tries_left in reversed(range(5)):
            try:
                remove(folder)
                return
            except OSError as err:
                if tries_left == 0:
                    self._log.warning('The folder %r could not be removed: %s', folder, err)
                    return
                _make_deletable(folder)
                # Windows can keep a folder in use for a moment after a process has ended.
                time.sleep(0.1)


class _SignsOfLife:
    "A sign is a line of output or a change in the folder."

    def __init__(self, folder: str):
        self._folder = folder
        self._last_sign = self._last_look = time.monotonic()
        self._content = _sizes_and_times(folder)

    def note(self) -> None:
        self._last_sign = time.monotonic()

    def silent_seconds(self) -> float:
        now = time.monotonic()
        if now - max(self._last_sign, self._last_look) >= _SECONDS_BETWEEN_LOOKS:
            self._last_look = now
            content = _sizes_and_times(self._folder)
            if content != self._content:
                self._content = content
                self.note()
        return time.monotonic() - self._last_sign


async def _wait_for_thread(future: asyncio.Future, cancel: Callable[[], None]) -> Any:
    "Also after a cancel, because the thread still works with files."
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        cancel()
        await asyncio.gather(future, return_exceptions=True)
        raise


def _find_result(folder: str, naming: FileNaming, log: logging.Logger | logging.LoggerAdapter) -> ProgramResult:
    try:
        status = os.lstat(folder)
    except FileNotFoundError:
        log.warning('The external program succeeded, but has deleted its working folder')
        return ProgramResult(folder, {}, None, is_known=False)
    if not _is_real_folder(status):
        log.warning('The external program has replaced its working folder with a link. %r stays as it is', folder)
        return ProgramResult(folder, {}, None, is_known=False)

    _make_folder_writable(folder)
    entries = []
    for path, status in _walk(folder):
        # Without the right to write, a folder can not be moved, and nothing in it can be renamed or deleted.
        _make_folder_writable(path)
        entries.append((path, status))
    _remove_links_to_other_folders(folder, entries, log)
    _make_names_storable(entries, naming, log)

    parts = {name: ProgramPart([], []) for name in sorted(os.listdir(folder))}
    largest_file, largest_size = None, -1
    for path, status in _walk(folder):
        path_inside = os.path.relpath(path, folder)
        part = parts.setdefault(path_inside.split(os.sep, 1)[0], ProgramPart([], []))
        (part.folders if _is_real_folder(status) else part.files).append(path_inside)
        is_storable = stat.S_ISREG(status.st_mode) and not _INVALID_CHARACTER.search(path)
        if is_storable and status.st_size > largest_size:
            largest_file, largest_size = path_inside, status.st_size
    if largest_file is None:
        log.warning(
            'The external program succeeded, but left no file that Moodle-DL can remember in its working folder'
        )
    return ProgramResult(folder, parts, largest_file)


def _remove_links_to_other_folders(
    folder: str, entries: list[tuple[str, os.stat_result]], log: logging.Logger | logging.LoggerAdapter
) -> None:
    "An activity can have the name of such a link, and its files belong into the archive. A link to a file stays."
    real_folder = os.path.realpath(folder)
    for path, status in list(entries):
        if not stat.S_ISLNK(status.st_mode) and getattr(status, 'st_reparse_tag', 0) != _JUNCTION_TAG:
            continue
        target = os.path.realpath(path)
        if not os.path.isfile(target) and not Path(target).is_relative_to(real_folder):
            os.unlink(path)
            entries.remove((path, status))
            log.warning('Removed the link %r that the external program has left, because it leads to %r', path, target)


def _make_names_storable(
    entries: list[tuple[str, os.stat_result]], naming: FileNaming, log: logging.Logger | logging.LoggerAdapter
) -> None:
    "The database refuses names that are no valid Unicode, for example those of old servers and archives."
    # The content of a folder comes first, because the path changes with the name of the folder.
    for path, status in reversed(entries):
        parent, name = os.path.split(path)
        if _INVALID_CHARACTER.search(name):
            valid_name = naming.truncate(_INVALID_CHARACTER.sub(_read_as_western, name), is_file=True)
            new_path = PT.get_unused_path_without_added_dot(
                os.path.join(parent, valid_name), is_folder=_is_real_folder(status)
            )
            try:
                os.rename(path, new_path)
            except (OSError, ValueError) as err:
                log.warning('%r has a name that Moodle-DL can not remember, and can not be renamed: %s', path, err)


def _read_as_western(invalid_character: re.Match) -> str:
    byte = ord(invalid_character[0]) - 0xDC00
    return bytes([byte]).decode('cp1252', errors='replace') if 0x80 <= byte <= 0xFF else '\N{REPLACEMENT CHARACTER}'


def _walk(folder: str) -> Iterator[tuple[str, os.stat_result]]:
    "Everything in the folder, without following links. The caller can change a folder before its content is read."
    folders = [folder]
    while folders:
        parent = folders.pop()
        try:
            names = sorted(os.listdir(parent))
        except OSError:
            continue
        for name in names:
            path = os.path.join(parent, name)
            try:
                status = os.lstat(path)
            except OSError:
                continue
            yield path, status
            if _is_real_folder(status):
                folders.append(path)


def _is_real_folder(status: os.stat_result) -> bool:
    "A junction of Windows looks like a folder, but its content is somewhere else."
    return stat.S_ISDIR(status.st_mode) and getattr(status, 'st_reparse_tag', 0) != _JUNCTION_TAG


def _sizes_and_times(folder: str) -> dict[str, tuple[int, int]]:
    return {path: (status.st_size, status.st_mtime_ns) for path, status in _walk(folder)}


def _make_folder_writable(path: str) -> None:
    with contextlib.suppress(OSError):
        status = os.lstat(path)
        if _is_real_folder(status) and status.st_mode & stat.S_IRWXU != stat.S_IRWXU:
            os.chmod(path, stat.S_IMODE(status.st_mode) | stat.S_IRWXU)


def _make_deletable(folder: str) -> None:
    "Changes nothing outside the folder, also if a link or a second name of a file leads there."
    with contextlib.suppress(OSError):
        if not _is_real_folder(os.lstat(folder)):
            return
        _make_folder_writable(folder)
        for path, status in _walk(folder):
            _make_folder_writable(path)
            # Only Windows needs a writable file to delete it.
            is_only_name = stat.S_ISREG(status.st_mode) and status.st_nlink == 1
            if _ON_WINDOWS and is_only_name and not status.st_mode & stat.S_IWRITE:
                with contextlib.suppress(OSError):
                    os.chmod(path, stat.S_IWRITE)


def _split_command(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=False)
    lexer.whitespace_split = True
    lexer.commenters = ''
    if _ON_WINDOWS:
        # There a backslash separates folders.
        lexer.escape = ''
    try:
        return list(lexer)
    except ValueError as err:
        raise ExternalProgramError(f'A command in {_OPTION_NAME} is not valid: {err}') from err


def _find_program(program: str) -> str:
    "The path is absolute, because a relative one would lead to files that were downloaded from a course."
    path = shutil.which(program)
    if path is None:
        raise ExternalProgramError(
            f'The program {program!r} was not found. Install it or correct {_OPTION_NAME} in config.json'
        )
    if _ON_WINDOWS and (_is_run_by_cmd(path) or _is_run_by_cmd(os.path.realpath(path))):
        raise ExternalProgramError(
            f'{program!r} in {_OPTION_NAME} is a batch file or cmd.exe. These can run a part of an address from a'
            ' course as a command. Use the program that the batch file starts'
        )
    return os.path.abspath(path)


def _is_run_by_cmd(path: str) -> bool:
    "cmd.exe takes a part of a URL such as &calc for a command, and Python does not quote for it."
    name = PureWindowsPath(path).name.rstrip(' .').lower()
    return name in ('cmd', 'cmd.exe') or name.endswith(('.bat', '.cmd'))


def _is_running(process: subprocess.Popen) -> bool:
    try:
        process.wait(_POLL_SECONDS)
    except subprocess.TimeoutExpired:
        return True
    return False


def _end_with_children(process: subprocess.Popen) -> None:
    "Also after a normal end, because a process left behind could still write to the folder."
    if _ON_WINDOWS:
        if process.poll() is None:
            _kill_tree_on_windows(process)
    else:
        if process.poll() is None:
            _signal_group(process, signal.SIGTERM)
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(_SECONDS_TO_END)
        _signal_group(process, signal.SIGKILL)
    process.wait()


def _signal_group(process: subprocess.Popen, number: int) -> None:
    # The id stays reserved while the group has members. After that it could belong to another program, but not within
    # the moment since wait(). macOS denies the permission if all processes of the group have ended.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, number)


def _kill_tree_on_windows(process: subprocess.Popen) -> None:
    taskkill = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'taskkill.exe')
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(
            [taskkill, '/PID', str(process.pid), '/T', '/F'],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=environment_for_other_programs(),
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=10,
            check=False,
        )
    process.kill()
