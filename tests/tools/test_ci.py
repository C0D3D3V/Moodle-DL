"""The quality gate scripts/ci.py, run in a subprocess with small programs in place of ruff, pytest and so on."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'

WAIT_FOR_FILE = """
import sys, time
from pathlib import Path
mine, other = map(Path, sys.argv[1:])
mine.touch()
deadline = time.monotonic() + 30
while not other.exists():
    if time.monotonic() > deadline:
        sys.exit('The other gate did not start')
    time.sleep(0.01)
"""
SLEEP = """
import os, sys, time
from pathlib import Path
Path(sys.argv[1]).write_text(str(os.getpid()))
time.sleep(60)
"""
START_A_WORKER = f"""
import subprocess, sys
subprocess.run([sys.executable, '-c', {SLEEP!r}, sys.argv[1]])
"""


def python(code: str, *args) -> list[str]:
    return [sys.executable, '-c', code, *map(str, args)]


def start_ci(gates: list[tuple[str, list[str]]], *flags: str, fixes=()) -> subprocess.Popen:
    code = (
        'import signal, sys, ci;'
        # A shell starts background jobs with SIGINT ignored, and children inherit that.
        'signal.signal(signal.SIGINT, signal.default_int_handler);'
        f'ci.gates = lambda fast: [ci.Gate(*gate) for gate in {gates!r}];'
        f'ci.FIXES = [ci.Gate(*fix) for fix in {list(fixes)!r}];'
        'sys.exit(ci.main())'
    )
    return subprocess.Popen(
        python(code, *flags),
        env={**os.environ, 'PYTHONPATH': str(SCRIPTS)},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def run_ci(*args, **options) -> tuple[int, str]:
    process = start_ci(*args, **options)
    output, _ = process.communicate(timeout=60)
    return process.returncode, output


def is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def wait_until(condition, seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, 'Nothing happened in time'
        time.sleep(0.02)


def test_gates_run_at_the_same_time(tmp_path):
    first, second = tmp_path / 'first', tmp_path / 'second'

    status, output = run_ci(
        [('one', python(WAIT_FOR_FILE, first, second)), ('two', python(WAIT_FOR_FILE, second, first))]
    )

    assert status == 0
    assert output.endswith('All gates passed.\n')


def test_a_failed_gate_names_itself_and_shows_its_output_in_the_usual_order():
    slow = python('import time; time.sleep(0.5); print("slow output")')
    red = python('import sys; print("what is wrong"); sys.exit("and why")')

    status, output = run_ci([('slow', slow), ('red', red), ('green', python('print("green output")'))])

    assert status == 1
    order = ['slow output', '<== slow: ok', '==> red:', 'what is wrong', '<== red: FAILED (exit 1)']
    order += ['green output', '<== green: ok', 'Failed gates: red\n']
    positions = [output.rindex(text) for text in order]
    assert positions == sorted(positions)
    assert '\nand why\n' in output


def test_a_gate_with_much_output_does_not_block():
    status, output = run_ci([('loud', python('print("x" * 5_000_000)')), ('quiet', python(''))])

    assert status == 0
    assert output.count('x' * 5_000_000) == 1


def test_fixes_run_one_after_the_other_before_the_gates(tmp_path):
    log = tmp_path / 'log'
    write = 'import sys, time; time.sleep(float(sys.argv[2])); open(sys.argv[1], "a").write(sys.argv[3])'
    fixes = [('format', python(write, log, 0.3, 'a')), ('fix', python(write, log, 0.1, 'b'))]

    status, _ = run_ci([('check', python(write, log, 0, 'c'))], '--fix', fixes=fixes)

    assert status == 0
    assert log.read_text() == 'abc'


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows can not send these signals to one process')
@pytest.mark.parametrize('sent_signal', [signal.SIGINT, signal.SIGTERM])
def test_an_interrupted_run_leaves_no_gate_behind(tmp_path, sent_signal):
    gate_pid, worker_pid = tmp_path / 'gate', tmp_path / 'worker'
    process = start_ci([('gate', python(SLEEP, gate_pid)), ('with worker', python(START_A_WORKER, worker_pid))])
    wait_until(lambda: all(path.exists() and path.read_text() for path in (gate_pid, worker_pid)))

    process.send_signal(sent_signal)
    output, _ = process.communicate(timeout=30)

    assert process.returncode == 130
    assert 'Interrupted' in output
    wait_until(lambda: not any(is_running(int(path.read_text())) for path in (gate_pid, worker_pid)))


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows does not know whether a process id is still in use')
def test_a_gate_that_can_not_start_leaves_no_other_gate_behind(tmp_path):
    pid_file = tmp_path / 'pid'

    status, output = run_ci([('sleeps', python(SLEEP, pid_file)), ('missing', ['no-such-program'])])

    assert status == 1
    assert 'no-such-program' in output
    assert not pid_file.exists() or not is_running(int(pid_file.read_text()))
