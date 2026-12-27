"""Run every quality gate that CI runs, all at the same time. Exit status 0 means the tree is green.

    uv run python scripts/ci.py            # all gates
    uv run python scripts/ci.py --fast     # skip the GUI tests and the translation check
    uv run python scripts/ci.py --fix      # let ruff fix and format first

The output of each gate is printed as one block, always in the same order. The tests are spread over worker
processes, at most 6; PYTEST_XDIST_AUTO_NUM_WORKERS=<n> asks for fewer. GUI tests run on the Qt `offscreen` platform
unless QT_QPA_PLATFORM is already set.
"""

import argparse
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import IO

# More workers gain little and take the cores from gates that run in other worktrees.
MAX_TEST_WORKERS = 6
WORKER_OPTIONS = ['-n', 'auto', '--maxprocesses', str(MAX_TEST_WORKERS), '--dist', 'worksteal']
PYTEST = [sys.executable, '-m', 'pytest', '-q', *WORKER_OPTIONS]
POLL_SECONDS = 0.05
SECONDS_TO_STOP = 5


@dataclass(frozen=True)
class Gate:
    name: str
    command: list[str]


FIXES = [
    Gate('ruff format', ['ruff', 'format']),
    Gate('ruff fix', ['ruff', 'check', '--fix']),
]


def gates(fast: bool) -> list[Gate]:
    checks = [
        Gate('ruff check', ['ruff', 'check']),
        Gate('ruff format --check', ['ruff', 'format', '--check']),
        Gate('import layers', ['lint-imports']),
        Gate('writing style', [sys.executable, 'scripts/check_style.py']),
    ]
    if fast:
        return [*checks, Gate('tests (without GUI)', [*PYTEST, '-m', 'not gui'])]
    return [
        *checks,
        Gate('tests', PYTEST),
        Gate('translations', [sys.executable, 'scripts/check_translations.py']),
    ]


@dataclass
class RunningGate:
    gate: Gate
    process: subprocess.Popen
    output: IO[str]
    started: float = field(default_factory=time.monotonic)
    seconds: float | None = None

    @classmethod
    def start(cls, gate: Gate, env: Mapping[str, str]) -> 'RunningGate':
        # A file never fills up like a pipe, so no gate waits until its output is read.
        output = tempfile.TemporaryFile('w+', errors='replace')
        process = subprocess.Popen(
            gate.command,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            # The own group lets stop() reach the test workers too. Windows ignores the argument.
            process_group=0,
        )
        return cls(gate, process, output)

    def has_ended(self) -> bool:
        if self.seconds is None and self.process.poll() is not None:
            self.seconds = time.monotonic() - self.started
        return self.seconds is not None

    def print_result(self) -> None:
        self.output.seek(0)
        text = self.output.read().rstrip('\n')
        exit_status = self.process.returncode
        status = 'ok' if exit_status == 0 else f'FAILED (exit {exit_status})'
        print(f'==> {self.gate.name}: {" ".join(self.gate.command)}')
        if text:
            print(text)
        print(f'<== {self.gate.name}: {status} in {self.seconds:.1f}s\n', flush=True)


def send_to_gate(run: RunningGate, signal_name: str) -> None:
    "Signals the process of a gate that has not ended, on POSIX with all processes that it started."
    if sys.platform == 'win32':
        run.process.kill()
    else:
        os.killpg(run.process.pid, getattr(signal, signal_name))


def stop(running: list[RunningGate]) -> None:
    unfinished = [run for run in running if run.process.poll() is None]
    for run in unfinished:
        send_to_gate(run, 'SIGTERM')
    deadline = time.monotonic() + SECONDS_TO_STOP
    for run in unfinished:
        try:
            run.process.wait(max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            send_to_gate(run, 'SIGKILL')
            run.process.wait()


def run_at_the_same_time(gates_to_run: Iterable[Gate], env: Mapping[str, str]) -> list[str]:
    "Returns the names of the failed gates. No gate is left running when this function is left."
    running = []
    try:
        for gate in gates_to_run:
            running.append(RunningGate.start(gate, env))
        not_printed = list(running)
        while not_printed:
            # Every gate is asked, also those that are printed later, so that each time is right.
            ended = [run.has_ended() for run in not_printed]
            if ended[0]:
                not_printed.pop(0).print_result()
            else:
                time.sleep(POLL_SECONDS)
        return [run.gate.name for run in running if run.process.returncode != 0]
    finally:
        stop(running)
        for run in running:
            run.output.close()


def interrupt(*_) -> None:
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--fast', action='store_true', help='skip GUI tests and the translation check')
    parser.add_argument('--fix', action='store_true', help='run ruff with --fix and the formatter first')
    args = parser.parse_args()

    env = dict(os.environ)
    env.setdefault('QT_QPA_PLATFORM', 'offscreen')
    if sys.platform == 'win32':
        # Without a console Python writes in the ANSI code page, which lacks characters that some gates print.
        env.setdefault('PYTHONIOENCODING', ':backslashreplace')
    sys.stdout.reconfigure(errors='backslashreplace')
    signal.signal(signal.SIGTERM, interrupt)

    failed = []
    try:
        if args.fix:
            for fix in FIXES:
                failed += run_at_the_same_time([fix], env)
        failed += run_at_the_same_time(gates(args.fast), env)
    except KeyboardInterrupt:
        print('Interrupted, the gates were stopped.', flush=True)
        return 130

    if failed:
        print('Failed gates: ' + ', '.join(failed))
        return 1
    print('All gates passed.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
