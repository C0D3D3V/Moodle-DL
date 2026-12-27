"""Runs a program that the user configured in external_file_downloaders."""

import asyncio
import contextlib
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

URL_PLACEHOLDER = '%U'

_ON_WINDOWS = sys.platform == 'win32'
_POLL_SECONDS = 0.1
# The GUI waits only two seconds for cancelled downloads when it is closed.
_SECONDS_TO_END = 1
_SECONDS_FOR_LAST_OUTPUT = 1
_MAX_LINE_LENGTH = 1000
_LAST_LINES = 20

_ANSI_SEQUENCE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
_CONTROL_CHARACTER = re.compile(r'[\x00-\x08\x0a-\x1f\x7f-\x9f]')


class ExternalProgramError(Exception):
    "The message is for the user and contains neither the URL nor output of the program."


class ExternalProgram:
    def __init__(self, command: str, url: str):
        """
        @param command: As in config.json. It is split like in a shell, but no shell runs it.
        @param url: Replaces %U. It comes from a course, so it is never split and has to be a web address.
        """
        program, *arguments = _split_command(command) or ['']
        if not any(URL_PLACEHOLDER in argument for argument in arguments):
            raise ExternalProgramError(
                f'The command {program!r} in external_file_downloaders needs a program and the argument %U for the URL'
            )
        url = url.strip()
        if not re.match('https?://', url, re.IGNORECASE):
            raise ExternalProgramError('Only http and https addresses are given to external programs')
        self.name = os.path.basename(program)
        self.last_lines: deque[str] = deque(maxlen=_LAST_LINES)
        self._arguments = [
            _find_program(program),
            *(argument.replace(URL_PLACEHOLDER, url) for argument in arguments),
        ]

    async def run(
        self,
        folder: str,
        thread_pool: ThreadPoolExecutor,
        should_stop: Callable[[], bool],
        report_line: Callable[[str], None],
    ) -> bool:
        """
        Run the program in the folder. It has ended when this returns or raises, also after a cancel.
        Not based on asyncio.create_subprocess_exec, because the event loop that main() selects on Windows has none.

        @param should_stop: Asked again and again from another thread. Once it is True, it has to stay so
        @param report_line: Gets each line of the output, from another thread
        @return: False if the program was stopped
        """
        is_cancelled = threading.Event()
        job = thread_pool.submit(
            self._run_until_end, folder, lambda: is_cancelled.is_set() or should_stop(), report_line
        )
        end_of_job = asyncio.wrap_future(job)
        try:
            return await asyncio.shield(end_of_job)
        except asyncio.CancelledError:
            is_cancelled.set()
            job.cancel()
            # A second Ctrl+C cancels again, but the caller can delete the folder only after the program has ended.
            while not job.done():
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.wait([end_of_job])
            raise

    def _run_until_end(self, folder: str, should_stop: Callable[[], bool], report_line: Callable[[str], None]) -> bool:
        if should_stop():
            return False
        process = self._start(folder)
        reader = threading.Thread(target=self._read_output, args=(process, report_line), daemon=True)
        try:
            reader.start()
            while _is_running(process):
                if should_stop():
                    return False
        finally:
            _end_with_children(process)
            # The output ends when the last child has ended. One that has detached itself can keep it open for good.
            reader.join(_SECONDS_FOR_LAST_OUTPUT)
        if process.returncode != 0:
            raise ExternalProgramError(
                f'The external program {self.name!r} failed with exit status {process.returncode}.'
                ' The log contains its last output'
            )
        return True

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

    def _read_output(self, process: subprocess.Popen, report_line: Callable[[str], None]) -> None:
        with process.stdout as output:
            while part := output.readline(_MAX_LINE_LENGTH):
                line = _CONTROL_CHARACTER.sub('', _ANSI_SEQUENCE.sub('', part)).strip()
                if line:
                    self.last_lines.append(line)
                    report_line(line)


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
        raise ExternalProgramError(f'A command in external_file_downloaders is not valid: {err}') from err


def _find_program(program: str) -> str:
    "The path is absolute, because a relative one would lead to files that were downloaded from a course."
    path = shutil.which(program)
    if path is None:
        raise ExternalProgramError(
            f'The program {program!r} was not found. Install it or correct external_file_downloaders in config.json'
        )
    if _ON_WINDOWS and path.rstrip(' .').lower().endswith(('.bat', '.cmd')):
        # Windows runs them with cmd.exe, which takes a part of a URL such as &calc for a command.
        raise ExternalProgramError(
            f'{program!r} in external_file_downloaders is a batch file. These are not safe with addresses from a'
            ' course. Use the program that it starts'
        )
    return os.path.abspath(path)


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
    # The system does not use the id again while the group has members. macOS denies the permission if all processes
    # of the group have ended.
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
