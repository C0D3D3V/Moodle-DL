"""Run the quality gates at the same time. Exit status 0 means the tree is green.

    uv run python scripts/ci.py            # all gates
    uv run python scripts/ci.py --fast     # skip the GUI tests and the translation check
    uv run python scripts/ci.py --fix      # let ruff fix and format first

The output of each gate is printed as one block, always in the same order. Exit status 1 means that a gate
failed, 130, 143 or 129 that the run was interrupted (Ctrl+C, SIGTERM, SIGHUP).

The tests without GUI are spread over at most 5 worker processes; PYTEST_XDIST_AUTO_NUM_WORKERS=<n> asks for
fewer. The GUI tests run in one process, on the Qt `offscreen` platform unless QT_QPA_PLATFORM is already set.
"""

import argparse
import locale
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass, field

# More workers gain little and take the cores from gates that run in other worktrees.
MAX_TEST_WORKERS = 5
# A test that takes longer prints where it hangs.
SECONDS_UNTIL_STACK_DUMP = 60
PYTEST = [sys.executable, '-u', '-m', 'pytest', '-q', '-o', f'faulthandler_timeout={SECONDS_UNTIL_STACK_DUMP}']
WORKERS = ['-n', 'auto', '--maxprocesses', str(MAX_TEST_WORKERS), '--dist', 'worksteal', '-p', 'tests.worker_exits']
# Not for the tests: they would hand it to moodle-dl and hide its encoding errors.
PYTHON_TOOL_ENV = {'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1'}

POLL_SECONDS = 0.05
SECONDS_TO_STOP = 5


@dataclass(frozen=True)
class Gate:
    name: str
    command: list[str]
    env: Mapping[str, str] = field(default_factory=dict)


FIXES = [
    Gate('ruff format', ['ruff', 'format']),
    Gate('ruff fix', ['ruff', 'check', '--fix']),
]


def gates(fast: bool) -> list[Gate]:
    fast_gates = [
        Gate('ruff check', ['ruff', 'check']),
        Gate('ruff format --check', ['ruff', 'format', '--check']),
        Gate('import layers', ['lint-imports'], PYTHON_TOOL_ENV),
        Gate('writing style', [sys.executable, 'scripts/check_style.py'], PYTHON_TOOL_ENV),
        Gate('tests (without GUI)', [*PYTEST, *WORKERS, '-m', 'not gui']),
    ]
    if fast:
        return fast_gates
    return [
        *fast_gates,
        # In one process, because a worker that crashes in Qt while it ends is harder to notice.
        Gate('tests (GUI)', [*PYTEST, '-m', 'gui']),
        Gate('translations', [sys.executable, 'scripts/check_translations.py'], PYTHON_TOOL_ENV),
    ]


class StopSignals:
    "Remembers the first signal that asks to stop. Signals that the caller ignores (nohup) stay ignored."

    def __init__(self) -> None:
        self.received: int | None = None
        for name in ('SIGINT', 'SIGTERM', 'SIGHUP'):
            number = getattr(signal, name, None)
            if number is not None and signal.getsignal(number) != signal.SIG_IGN:
                signal.signal(number, self._remember)

    def _remember(self, number: int, _frame) -> None:
        self.received = self.received or number


class GateRun:
    """A started gate. `status` is None while it runs.

    On POSIX a gate is the leader of its own process group, so the test workers can be stopped with it. On Windows
    only the gate itself is stopped; Ctrl+C reaches the other processes through the console.
    """

    def __init__(self, gate: Gate, env: Mapping[str, str]) -> None:
        self.gate = gate
        self.status: str | None = None
        self.seconds = 0.0
        self._started = time.monotonic()
        # A file never fills up like a pipe, so no gate waits until its output is read.
        self._output = tempfile.TemporaryFile()
        self._process: subprocess.Popen | None = None
        try:
            self._process = subprocess.Popen(
                gate.command,
                env={**env, **gate.env},
                stdin=subprocess.DEVNULL,
                stdout=self._output,
                stderr=subprocess.STDOUT,
                process_group=0,
            )
        except OSError as error:
            self._end(f'FAILED (could not start: {error})')

    def update(self) -> None:
        if self.status is None and self._process.poll() is not None:
            self.kill()
            exit_status = self._process.returncode
            self._end('ok' if exit_status == 0 else f'FAILED (exit {exit_status})')

    def interrupt(self) -> None:
        if self.status is None:
            self._end('interrupted')

    def _end(self, status: str) -> None:
        self.status = status
        self.seconds = time.monotonic() - self._started

    def terminate(self) -> None:
        if sys.platform == 'win32':
            self._process.terminate()
        else:
            self._signal_group(signal.SIGTERM)

    def kill(self) -> None:
        if sys.platform == 'win32':
            self._process.kill()
        else:
            self._signal_group(signal.SIGKILL)

    def has_processes(self) -> bool:
        gate_runs = self._process.poll() is None
        return gate_runs if sys.platform == 'win32' else self._signal_group(0)

    def _signal_group(self, number: int) -> bool:
        "Returns whether the group still has a process."
        try:
            os.killpg(self._process.pid, number)
        # macOS denies the permission if all processes of the group have ended but were not collected.
        except (ProcessLookupError, PermissionError):
            return False
        return True

    def print_result(self) -> None:
        print(f'==> {self.gate.name}: {" ".join(self.gate.command)}')
        output = self._read_output()
        if output:
            print(output)
        print(f'<== {self.gate.name}: {self.status} in {self.seconds:.1f}s\n', flush=True)

    def _read_output(self) -> str:
        self._output.seek(0)
        data = self._output.read()
        self._output.close()
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            text = data.decode(locale.getpreferredencoding(False), errors='replace')
        return text.replace('\r\n', '\n').rstrip('\n')


def stop(runs: list[GateRun]) -> None:
    unfinished = [run for run in runs if run.status is None]
    for run in unfinished:
        run.terminate()
    deadline = time.monotonic() + SECONDS_TO_STOP
    while any(run.has_processes() for run in unfinished) and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
    for run in unfinished:
        run.kill()
        run.interrupt()


def run_at_the_same_time(gates_to_run: list[Gate], env: Mapping[str, str], signals: StopSignals) -> list[str]:
    "Returns the names of the gates that failed. After a signal, all gates are stopped and their output is printed."
    print(f'Running: {", ".join(gate.name for gate in gates_to_run)}\n', flush=True)
    runs = [GateRun(gate, env) for gate in gates_to_run]
    not_printed = list(runs)
    try:
        while not_printed:
            for run in not_printed:
                run.update()
            if signals.received:
                stop(runs)
            if not_printed[0].status is None:
                time.sleep(POLL_SECONDS)
            else:
                not_printed.pop(0).print_result()
    finally:
        stop(runs)
    return [run.gate.name for run in runs if run.status != 'ok']


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--fast', action='store_true', help='skip GUI tests and the translation check')
    parser.add_argument('--fix', action='store_true', help='run ruff with --fix and the formatter first')
    args = parser.parse_args()

    env = dict(os.environ)
    env.setdefault('QT_QPA_PLATFORM', 'offscreen')
    # Options such as `-k` would let a part of the tests pass for all of them.
    env.pop('PYTEST_ADDOPTS', None)
    sys.stdout.reconfigure(errors='backslashreplace')

    signals = StopSignals()
    steps = [[fix] for fix in FIXES] if args.fix else []
    steps.append(gates(args.fast))
    failed = []
    for step in steps:
        failed += run_at_the_same_time(step, env, signals)
        if signals.received:
            print('Interrupted, the gates were stopped.')
            return 128 + signals.received

    if failed:
        print('Failed gates: ' + ', '.join(failed))
        return 1
    print('All gates passed.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
