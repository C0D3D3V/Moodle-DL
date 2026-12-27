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
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import PureWindowsPath
from typing import Any

from moodle_dl.utils import PathTools as PT

URL_PLACEHOLDER = '%U'
OPTION = 'external_file_downloaders'

_ON_WINDOWS = sys.platform == 'win32'
_POLL_SECONDS = 0.1
# The GUI waits only two seconds for cancelled downloads when it is closed.
_SECONDS_TO_END = 1
_SECONDS_FOR_LAST_OUTPUT = 1
_SECONDS_BETWEEN_LOOKS = 60
_SECONDS_BETWEEN_SILENCE_WARNINGS = 600
_MAX_LINE_LENGTH = 1000
_LAST_LINES = 20

_ANSI_SEQUENCE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
_CONTROL_CHARACTER = re.compile(r'[\x00-\x08\x0a-\x1f\x7f-\x9f]')


class ExternalProgramError(Exception):
    "The message is for the user and contains neither the URL nor output of the program."


def find_command(commands: Any, host: str) -> Any:
    """
    @param commands: The option as it is in config.json
    @return: The entry of the host, None if there is none. ExternalProgram checks it.
    """
    if commands is None:
        return None
    if not isinstance(commands, dict):
        raise ExternalProgramError(f'{OPTION} in config.json must be an object with a command for each host')
    for configured_host, command in commands.items():
        if configured_host.strip().lower() == host and command != '':
            if not isinstance(command, str):
                raise ExternalProgramError(f'The entry {configured_host!r} of {OPTION} in config.json must be a text')
            return command
    return None


class ExternalProgram:
    def __init__(self, command: str, url: str, log: logging.Logger | logging.LoggerAdapter):
        """
        @param command: As in config.json. It is split like in a shell, but no shell runs it.
        @param url: Replaces %U. It comes from a course, so it is never split and has to be a web address.
        """
        program, *arguments = _split_command(command) or ['']
        if not any(URL_PLACEHOLDER in argument for argument in arguments):
            raise ExternalProgramError(
                f'The command {program!r} in {OPTION} needs a program and the argument %U for the URL'
            )
        url = url.strip()
        if not re.match('https?://', url, re.IGNORECASE):
            raise ExternalProgramError('Only http and https addresses are given to external programs')
        self.name = os.path.basename(program)
        self._log = log
        self._arguments = [
            _find_program(program),
            *(argument.replace(URL_PLACEHOLDER, url) for argument in arguments),
        ]
        self._last_lines: deque[str] = deque(maxlen=_LAST_LINES)

    @contextlib.asynccontextmanager
    async def run_in_new_folder(
        self, parent_folder: str, thread_pool: ThreadPoolExecutor, is_skipped: Callable[[], bool]
    ) -> AsyncIterator[str]:
        """
        Run the program and give the folder with its files, which is deleted afterwards with all that is still in it.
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
            await _wait_for_thread(asyncio.wrap_future(job), cancel)
            yield folder
        finally:
            # While the job runs, its thread still needs the folder and deletes it.
            if job.done() and os.path.lexists(folder):
                await _wait_for_thread(
                    asyncio.get_running_loop().run_in_executor(None, self._remove_folder, folder), lambda: None
                )

    def _run_in(self, folder: str, should_stop: Callable[[], bool]) -> None:
        is_complete = False
        os.mkdir(folder)
        try:
            self._run_until_end(PT.absolute_path(folder), should_stop)
            is_complete = True
        finally:
            if not is_complete:
                self._remove_folder(folder)

    def _run_until_end(self, folder: str, should_stop: Callable[[], bool]) -> None:
        if should_stop():
            raise RuntimeError('Download skipped by user')
        self._log.info('Starting the external program %r', self.name)
        signs_of_life = _SignsOfLife(folder)
        next_warning = _SECONDS_BETWEEN_SILENCE_WARNINGS
        process = self._start(folder)
        reader = threading.Thread(target=self._read_output, args=(process, signs_of_life), daemon=True)
        try:
            reader.start()
            while _is_running(process):
                if should_stop():
                    raise RuntimeError('Download skipped by user')
                silent_seconds = signs_of_life.silent_seconds()
                if silent_seconds < _SECONDS_BETWEEN_SILENCE_WARNINGS:
                    next_warning = _SECONDS_BETWEEN_SILENCE_WARNINGS
                elif silent_seconds >= next_warning:
                    next_warning = silent_seconds + _SECONDS_BETWEEN_SILENCE_WARNINGS
                    self._log.warning(
                        'The external program %r still runs, but for %d minutes it has written no output and changed'
                        ' nothing in its folder. The run waits for it',
                        self.name,
                        silent_seconds // 60,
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

    def _remove_folder(self, folder: str) -> None:
        for tries_left in reversed(range(5)):
            try:
                shutil.rmtree(folder)
                return
            except OSError as err:
                if tries_left == 0:
                    self._log.warning('The folder %r could not be removed: %s', folder, err)
                    return
                _make_writable(folder)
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


async def _wait_for_thread(future: asyncio.Future, cancel: Callable[[], None]) -> None:
    "Also after a cancel, because the thread still works with files."
    try:
        await asyncio.shield(future)
    except asyncio.CancelledError:
        cancel()
        await asyncio.gather(future, return_exceptions=True)
        raise


def _sizes_and_times(folder: str) -> dict[str, tuple[int, int]]:
    found = {}
    for parent, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(parent, name)
            with contextlib.suppress(OSError):
                status = os.lstat(path)
                found[path] = (status.st_size, status.st_mtime_ns)
    return found


def _make_writable(folder: str) -> None:
    with contextlib.suppress(OSError):
        os.chmod(folder, stat.S_IRWXU)
        for parent, folders, files in os.walk(folder):
            for name in folders + files:
                path = os.path.join(parent, name)
                # chmod would change the target of a link.
                if not os.path.islink(path):
                    os.chmod(path, stat.S_IRWXU)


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
        raise ExternalProgramError(f'A command in {OPTION} is not valid: {err}') from err


def _find_program(program: str) -> str:
    "The path is absolute, because a relative one would lead to files that were downloaded from a course."
    path = shutil.which(program)
    if path is None:
        raise ExternalProgramError(
            f'The program {program!r} was not found. Install it or correct {OPTION} in config.json'
        )
    if _ON_WINDOWS and _is_run_by_cmd(path):
        raise ExternalProgramError(
            f'{program!r} in {OPTION} is a batch file or cmd.exe. These can run a part of an address from a course as'
            ' a command. Use the program that the batch file starts'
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
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=10,
            check=False,
        )
    process.kill()
