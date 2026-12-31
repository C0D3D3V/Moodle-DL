"""
Two double clicks at the same moment, for smoke_test.py. If none of them ends, it says what each one wrote and where it
was over the whole time.
"""

import contextlib
import itertools
import os
import re
import signal
import subprocess
import tempfile
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from sources import SYSTEM

# A slow computer is no failure.
LIMIT_SECONDS = 180
# Longer than any start that went well. What holds up a program can be over at the end.
_SECONDS_UNTIL_THE_FIRST_LOOK = 8
_SECONDS_BETWEEN_STACKS = re.compile(r'^Timeout \((\d+):(\d+):(\d+)\)!\n', re.MULTILINE)


@dataclass
class _DoubleClick:
    name: str
    program: subprocess.Popen
    output: Path
    # Of Python, see start_window.py
    stacks: Path
    # Of Qt and the system, by the moment of the look
    native_stacks: dict[str, str] = field(default_factory=dict)

    def describe(self) -> str:
        status = self.program.poll()
        state = 'still runs' if status is None else f'has ended with status {status}'
        parts = [
            f'===== The {self.name} (process {self.program.pid}) {state}',
            f'--- It wrote:\n{_read(self.output).strip() or "nothing"}',
            f'--- Its stacks of Python:\n{summarize_stacks(_read(self.stacks)) or "none, it did not get to Python"}',
            *(f'--- All its stacks {moment}:\n{stacks}' for moment, stacks in self.native_stacks.items()),
        ]
        return '\n'.join(parts)


@contextlib.contextmanager
def open_window(command: list[str], environment: dict[str, str]) -> Iterator[subprocess.Popen]:
    """
    Of two double clicks, one opens the window, and the other ends after this window has answered it. So the window is
    there and handles events.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        double_clicks = []
        try:
            for name in ('first start', 'second start'):
                double_clicks.append(_start(name, command, environment, Path(folder)))
            _wait_until_one_ends(double_clicks)
            statuses = [double_click.program.poll() for double_click in double_clicks]
            if sorted(statuses, key=str) != [0, None]:
                _look_at_native_stacks(double_clicks, 'at the end')
                print(*(double_click.describe() for double_click in double_clicks), sep='\n', flush=True)
                what = 'It took too long' if statuses == [None, None] else 'Not true'
                raise SystemExit(f'{what}: one window answers a second start: {statuses}')
            print(f'ok: one window answers a second start: {statuses}', flush=True)
            yield double_clicks[statuses.index(None)].program
        finally:
            for double_click in double_clicks:
                stop(double_click.program)


def _start(name: str, command: list[str], environment: dict[str, str], folder: Path) -> _DoubleClick:
    output, stacks = folder / f'output of the {name}', folder / f'stacks of the {name}'
    with output.open('wb') as file:
        program = start(command, environment | {'MOODLE_DL_FILE_FOR_STACKS': str(stacks)}, file)
    return _DoubleClick(name, program, output, stacks)


def _wait_until_one_ends(double_clicks: list[_DoubleClick]) -> None:
    started = time.monotonic()
    has_looked = False
    while all(double_click.program.poll() is None for double_click in double_clicks):
        seconds = time.monotonic() - started
        if seconds > LIMIT_SECONDS:
            return
        if seconds > _SECONDS_UNTIL_THE_FIRST_LOOK and not has_looked:
            has_looked = True
            _look_at_native_stacks(double_clicks, f'after {seconds:.0f} s')
        time.sleep(0.2)


def _look_at_native_stacks(double_clicks: list[_DoubleClick], moment: str) -> None:
    if SYSTEM != 'macos':
        return
    running = [double_click for double_click in double_clicks if double_click.program.poll() is None]
    # At the same time, because sample needs up to half a minute for one of them.
    with ThreadPoolExecutor() as pool:
        looks = pool.map(lambda double_click: _native_stacks(double_click.program.pid), running)
        for double_click, stacks in zip(running, looks, strict=True):
            double_click.native_stacks[moment] = stacks


def _native_stacks(process: int) -> str:
    seconds = 1
    try:
        looked = subprocess.run(
            ['sample', str(process), str(seconds), '-mayDie'],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return f'unknown, {error}'
    # A list of all libraries follows.
    return looked.stdout.decode(errors='replace').partition('\nBinary Images:')[0]


def summarize_stacks(text: str) -> str:
    "@param text: What faulthandler writes at regular intervals. Equal stacks that follow each other are shown once."
    interval = _SECONDS_BETWEEN_STACKS.search(text)
    if interval is None:
        return text.strip()
    hours, minutes, seconds = map(int, interval.groups())
    interval_seconds = hours * 3600 + minutes * 60 + seconds
    stacks = [part.strip() for part in _SECONDS_BETWEEN_STACKS.sub('\0', text).split('\0')[1:]]
    parts = []
    for stack, equal_ones in itertools.groupby(enumerate(stacks, 1), key=lambda numbered: numbered[1]):
        numbers = [number for number, _stack in equal_ones]
        parts.append(
            f'{numbers[0] * interval_seconds} s to {numbers[-1] * interval_seconds} s after its start:\n{stack}'
        )
    return '\n'.join(parts)


def start(command: list[str], environment: dict[str, str], output) -> subprocess.Popen:
    return subprocess.Popen(command, env=environment, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)


def stop(program: subprocess.Popen) -> None:
    if program.poll() is not None:
        return
    if SYSTEM == 'windows':
        program.kill()
    else:
        os.killpg(program.pid, signal.SIGKILL)
    program.wait()


def _read(file: Path) -> str:
    return file.read_text(encoding='utf-8', errors='replace') if file.exists() else ''
