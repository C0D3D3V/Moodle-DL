"""
A second program beside the test. It says that it is ready with a file and ends when another file appears: a pipe that
two programs read can block both on Windows. No wait here lasts for ever, and a failed one shows what the program wrote.
"""

import contextlib
import os
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.waiting import LIMIT_SECONDS, wait_until

_TOOLS = """
import os, sys, time
from pathlib import Path
_signs = Path({signs!r})
def say_ready():
    (_signs / 'pid.tmp').write_text(str(os.getpid()))
    os.replace(_signs / 'pid.tmp', _signs / 'pid')
def wait_for_the_end():
    last_moment = time.monotonic() + {limit}
    while not (_signs / 'may end').exists() and time.monotonic() < last_moment:
        time.sleep(0.01)
"""


class OtherProgram:
    def __init__(self, signs: Path, code: str, *args: str):
        """
        Returns when the program is ready.
        @param signs: A folder that does not exist yet
        @param code: Has to call say_ready(), and wait_for_the_end() if it should wait
        """
        signs.mkdir()
        self._signs = signs
        self._output = signs / 'output'
        tools = _TOOLS.format(signs=str(signs), limit=4 * LIMIT_SECONDS)
        with open(self._output, 'wb') as output:
            self._process = subprocess.Popen(
                [sys.executable, '-c', tools + code, *args],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        self._pid: int | None = None
        self._wait_until(self._is_ready_or_gone, 'get ready')
        if self._pid is None:
            pytest.fail(f'The other program ended before it was ready. {self._describe_end()}')

    @property
    def is_running(self) -> bool:
        return self._process.poll() is None

    def _is_ready_or_gone(self) -> bool:
        # Asked before the look at the file, because a program can get ready and end in between.
        has_ended = not self.is_running
        self._pid = self._read_pid()
        return self._pid is not None or has_ended

    def _read_pid(self) -> int | None:
        "@return: None if the program is not ready yet"
        # On Windows, a renamed file has its new name already while its writer still keeps all others from opening it.
        with contextlib.suppress(FileNotFoundError, PermissionError):
            return int((self._signs / 'pid').read_text())
        return None

    def allow_the_end(self) -> None:
        "Returns at once."
        (self._signs / 'may end').touch()

    def let_it_end(self) -> None:
        "Returns when it has ended."
        self.allow_the_end()
        self._wait_until(lambda: not self.is_running, 'end')

    def kill(self) -> None:
        "Returns when it has ended. Its children go on until clean_up()."
        # On Windows, the process of a virtual environment only starts the real one, so its own number is of no use.
        os.kill(self._pid, getattr(signal, 'SIGKILL', signal.SIGTERM))
        self._wait_until(lambda: not self.is_running, 'end after it was killed')

    def clean_up(self) -> None:
        (self._signs / 'may end').touch()
        if self.is_running:
            with contextlib.suppress(OSError):
                self.kill()

    def _wait_until(self, condition: Callable[[], bool], what: str) -> None:
        try:
            wait_until(condition)
        except AssertionError:
            end = self._describe_end()
            self._process.kill()
            pytest.fail(f'The other program did not {what} in {LIMIT_SECONDS} seconds. {end}')

    def _describe_end(self) -> str:
        status = 'It still runs' if self.is_running else f'It ended with status {self._process.returncode}'
        return f'{status} and wrote:\n{self._output.read_text(encoding="utf-8", errors="replace")}'
