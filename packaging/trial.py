"""What each step of smoke_test.py needs: to start and stop a program, to wait for something and to check it."""

import contextlib
import os
import signal
import subprocess
import time
from collections.abc import Callable

# A slow computer is no failure.
LIMIT_SECONDS = 180


def start(command: list[str], environment: dict[str, str], output) -> subprocess.Popen:
    return subprocess.Popen(command, env=environment, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)


def stop(program: subprocess.Popen) -> None:
    if program.poll() is not None:
        return
    # Windows has no groups of processes.
    if hasattr(os, 'killpg'):
        # The program can end at this moment. macOS can refuse the signal then.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(program.pid, signal.SIGKILL)
    program.kill()
    try:
        program.wait(timeout=30)
    except subprocess.TimeoutExpired:
        print(f'The process {program.pid} can not be stopped, it hangs in the system', flush=True)


def wait_until(is_true: Callable[[], bool]) -> None:
    deadline = time.monotonic() + LIMIT_SECONDS
    while not is_true():
        if time.monotonic() > deadline:
            raise SystemExit('It took too long')
        time.sleep(0.2)


def check(is_right: bool, what: str) -> None:
    if not is_right:
        raise SystemExit(f'Not true: {what}')
    print(f'ok: {what}', flush=True)
