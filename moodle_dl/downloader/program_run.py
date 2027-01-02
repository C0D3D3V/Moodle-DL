"""Starts a program that the user has configured, reads its output and ends it with all its children."""

import contextlib
import logging
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
from collections import deque
from collections.abc import Callable, Iterator
from typing import IO

from moodle_dl.censoring import PROGRAM_LOG, censor
from moodle_dl.downloader.windows_job import WindowsJob
from moodle_dl.packaged_program import environment_for_other_programs

_ON_WINDOWS = sys.platform == 'win32'
_POLL_SECONDS = 0.1
# The GUI waits only two seconds for cancelled downloads when it is closed.
_SECONDS_TO_END = 1
_SECONDS_FOR_LAST_OUTPUT = 1
# A program that waits for a broken disk can not even be killed, and the run must not wait for it.
_SECONDS_AFTER_KILL = 5
_MAX_LINE_LENGTH = 1000
# A secret that ends behind a part is complete in this rest and the next part. Only of a cookie, which is recognised by
# the name of its header, a piece can stay readable there.
_LONGEST_SECRET = 200
_LAST_LINES = 20

_ANSI_SEQUENCE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
_CONTROL_CHARACTER = re.compile(r'[\x00-\x08\x0a-\x1f\x7f-\x9f]')


def split_command(command: str) -> list[str]:
    """
    Like in a shell, but no shell runs it.
    @raise ValueError: A quote has no end.
    """
    lexer = shlex.shlex(command, posix=True, punctuation_chars=False)
    lexer.whitespace_split = True
    lexer.commenters = ''
    if _ON_WINDOWS:
        # There a backslash separates folders.
        lexer.escape = ''
    return list(lexer)


class ProgramNotStartedError(Exception):
    pass


class ProgramRun:
    def __init__(
        self, name: str, log: logging.Logger | logging.LoggerAdapter, max_logged_lines: int | None = None
    ) -> None:
        self._name = name
        self._log = log
        self._max_logged_lines = max_logged_lines
        self._last_lines: deque[str] = deque(maxlen=_LAST_LINES)
        self._lines_lock = threading.Lock()

    @property
    def last_lines(self) -> list[str]:
        with self._lines_lock:
            return list(self._last_lines)

    def run(
        self,
        arguments: list[str],
        folder: str,
        while_running: Callable[[int], None],
        stdin: IO[bytes] | int = subprocess.DEVNULL,
        on_output: Callable[[], None] = lambda: None,
    ) -> int:
        """
        Blocks until the program and its children have ended.
        @param while_running: Gets the process id again and again. An error in it ends the program and is raised.
        @param on_output: Is called in another thread
        @return: The exit status, negative if a signal has ended the program
        @raise ProgramNotStartedError: The system could not start it.
        """
        process = self._start(arguments, folder, stdin)
        job = WindowsJob(process) if _ON_WINDOWS else None
        reader = threading.Thread(target=self._read_output, args=(process, on_output), daemon=True)
        try:
            reader.start()
            while _is_running(process):
                while_running(process.pid)
        finally:
            _end_with_children(process, job)
            # The output ends when the last child has ended. One that has detached itself can keep it open for good.
            if reader.ident is not None:
                reader.join(_SECONDS_FOR_LAST_OUTPUT)
        return process.returncode

    def _start(self, arguments: list[str], folder: str, stdin: IO[bytes] | int) -> subprocess.Popen:
        # Without a terminal a program can not wait for a password that nobody enters.
        without_terminal = (
            {'creationflags': subprocess.CREATE_NO_WINDOW} if _ON_WINDOWS else {'start_new_session': True}
        )
        try:
            return subprocess.Popen(
                arguments,
                cwd=folder,
                env=environment_for_other_programs(),
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding='utf-8',
                errors='replace',
                **without_terminal,
            )
        except (OSError, ValueError) as err:
            PROGRAM_LOG.warning('%r could not be started: %s', arguments[0], err)
            # The text of an OSError ends with the path.
            raise ProgramNotStartedError(getattr(err, 'strerror', None) or type(err).__name__) from None

    def _read_output(self, process: subprocess.Popen, on_output: Callable[[], None]) -> None:
        number_of_lines = 0
        with process.stdout as output:
            for part in _read_censored_parts(output, on_output):
                line = _CONTROL_CHARACTER.sub('', _ANSI_SEQUENCE.sub('', part)).strip()
                if not line:
                    continue
                with self._lines_lock:
                    self._last_lines.append(line)
                number_of_lines += 1
                if self._max_logged_lines is None or number_of_lines <= self._max_logged_lines:
                    self._log.debug('%s: %s', self._name, line)
                elif number_of_lines == self._max_logged_lines + 1:
                    self._log.debug('The further output of %r is not logged, because there is so much', self._name)


def _read_censored_parts(output: IO[str], on_output: Callable[[], None]) -> Iterator[str]:
    "Lines, and long ones in parts, because some programs never end a line."
    rest = ''
    while part := output.readline(_MAX_LINE_LENGTH):
        on_output()
        text = censor(rest + part)
        rest = ''
        if len(part) == _MAX_LINE_LENGTH and not part.endswith('\n'):
            text, rest = text[:-_LONGEST_SECRET], text[-_LONGEST_SECRET:]
        yield text
    if rest:
        yield rest


def _is_running(process: subprocess.Popen) -> bool:
    try:
        process.wait(_POLL_SECONDS)
    except subprocess.TimeoutExpired:
        return True
    return False


def _end_with_children(process: subprocess.Popen, job: WindowsJob | None) -> None:
    "Also after a normal end, because a process left behind could still write to the folder."
    if _ON_WINDOWS:
        if process.poll() is None:
            _kill_tree_on_windows(process)
        if job is not None:
            job.end()
    else:
        try:
            if process.poll() is None:
                _signal_group(process, signal.SIGTERM)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(_SECONDS_TO_END)
        finally:
            # Also after a second Ctrl+C
            _signal_group(process, signal.SIGKILL)
    try:
        process.wait(_SECONDS_AFTER_KILL)
    except subprocess.TimeoutExpired:
        PROGRAM_LOG.warning('The process %d could not be ended', process.pid)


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
