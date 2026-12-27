"""The quality gate scripts/ci.py, run in a subprocess with small programs in place of ruff, pytest and so on."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import ci  # noqa: E402

POSIX_SIGNALS = [getattr(signal, name) for name in ('SIGINT', 'SIGTERM', 'SIGHUP') if hasattr(signal, name)]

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
LEAVE_A_WORKER_THAT_IGNORES_SIGTERM = f"""
import signal, subprocess, sys, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
subprocess.Popen([sys.executable, '-c', {SLEEP!r}, sys.argv[1]])
signal.signal(signal.SIGTERM, signal.SIG_DFL)
while not Path(sys.argv[1]).exists():
    time.sleep(0.01)
time.sleep(float(sys.argv[2]))
"""
CRASH_AFTER_THE_LAST_TEST = """
import atexit, os
def test_passes():
    atexit.register(os.abort)
"""
CRASH_IN_THE_LAST_HOOK = """
import os
def pytest_sessionfinish():
    if 'PYTEST_XDIST_WORKER' in os.environ:
        os._exit(0)
"""


def python(code: str, *args) -> list[str]:
    return [sys.executable, '-c', code, *map(str, args)]


def start_ci(gates: list[tuple[str, list[str]]], *flags: str, fixes=(), env=None) -> subprocess.Popen:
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
        env={**os.environ, **(env or {}), 'PYTHONPATH': str(SCRIPTS)},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def run_ci(*args, **options) -> tuple[int, str]:
    process = start_ci(*args, **options)
    output, _ = process.communicate(timeout=60)
    return process.returncode, output


def is_running(pid_file: Path) -> bool:
    "False too if the process was stopped before it wrote its id."
    pid = pid_file.read_text() if pid_file.exists() else ''
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    # A process that has ended keeps its id until its parent asks for the exit status.
    state = subprocess.run(['ps', '-o', 'stat=', '-p', pid], capture_output=True, text=True, check=False).stdout
    return not state.strip().startswith('Z')


def wait_until(condition, seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, 'Nothing happened in time'
        time.sleep(0.02)


def has_text(path: Path) -> bool:
    return path.exists() and path.read_text() != ''


def run_tests_like_the_gate(tmp_path: Path, options: list[str], **files: str) -> subprocess.CompletedProcess:
    for name, content in files.items():
        (tmp_path / f'{name}.py').write_text(content, encoding='utf-8')
    (tmp_path / 'pytest.ini').write_text('[pytest]\n')
    # pytest-qt refuses to start without PySide6.
    options = [*options, '-p', 'no:pytest-qt']
    return subprocess.run(
        [*ci.PYTEST, *options, '--rootdir', str(tmp_path), '-c', str(tmp_path / 'pytest.ini'), str(tmp_path)],
        cwd=REPO,
        # This test can itself run in a worker.
        env={name: value for name, value in os.environ.items() if not name.startswith('PYTEST_')},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_all_gates_are_run_and_fast_leaves_out_the_gui_and_the_translations():
    fast = ['ruff check', 'ruff format --check', 'import layers', 'writing style', 'tests (without GUI)']

    assert [gate.name for gate in ci.gates(fast=True)] == fast
    assert [gate.name for gate in ci.gates(fast=False)] == [*fast, 'tests (GUI)', 'translations']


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


def test_a_gate_that_can_not_start_is_red_and_the_others_still_run():
    status, output = run_ci([('missing', ['no-such-program']), ('red', python('import sys; sys.exit("the reason")'))])

    assert status == 1
    assert '<== missing: FAILED (could not start:' in output
    assert 'the reason' in output
    assert 'Failed gates: missing, red\n' in output


def test_fixes_run_one_after_the_other_before_the_gates(tmp_path):
    log = tmp_path / 'log'
    write = 'import sys, time; time.sleep(float(sys.argv[2])); open(sys.argv[1], "a").write(sys.argv[3])'
    fixes = [('format', python(write, log, 0.3, 'a')), ('fix', python(write, log, 0.1, 'b'))]

    status, _ = run_ci([('check', python(write, log, 0, 'c'))], '--fix', fixes=fixes)

    assert status == 0
    assert log.read_text() == 'abc'


def test_pytest_options_of_the_user_do_not_reach_the_gates():
    show = python('import os; print("options:", os.environ.get("PYTEST_ADDOPTS"))')

    _, output = run_ci([('tests', show)], env={'PYTEST_ADDOPTS': '-k nothing'})

    assert 'options: None' in output


@pytest.mark.parametrize('options', [[], ci.WORKERS], ids=['one process', 'workers'])
def test_a_crash_after_the_last_test_is_red(tmp_path, options):
    result = run_tests_like_the_gate(tmp_path, options, test_crash=CRASH_AFTER_THE_LAST_TEST)

    assert '1 passed' in result.stdout
    assert result.returncode != 0


def test_a_worker_that_is_lost_in_the_last_hook_is_red(tmp_path):
    files = {'conftest': CRASH_IN_THE_LAST_HOOK, 'test_one': 'def test_passes(): pass'}

    result = run_tests_like_the_gate(tmp_path, ci.WORKERS, **files)

    assert result.returncode == 1
    assert 'Test workers that crashed: gw' in result.stdout


def test_workers_that_end_normally_are_green(tmp_path):
    result = run_tests_like_the_gate(tmp_path, ci.WORKERS, test_one='def test_passes(): pass')

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows can not send these signals to one process')
@pytest.mark.parametrize('sent_signal', POSIX_SIGNALS)
def test_an_interrupted_run_leaves_no_gate_behind(tmp_path, sent_signal):
    gate_pid, worker_pid = tmp_path / 'gate', tmp_path / 'worker'
    process = start_ci([('gate', python(SLEEP, gate_pid)), ('with worker', python(START_A_WORKER, worker_pid))])
    wait_until(lambda: has_text(gate_pid) and has_text(worker_pid))

    process.send_signal(sent_signal)
    output, _ = process.communicate(timeout=30)

    assert process.returncode == 128 + sent_signal
    assert 'Interrupted' in output
    wait_until(lambda: not is_running(gate_pid) and not is_running(worker_pid))


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows can not send these signals to one process')
def test_a_second_signal_does_not_save_a_worker_that_ignores_the_first(tmp_path):
    worker_pid = tmp_path / 'worker'
    process = start_ci([('stubborn', python(LEAVE_A_WORKER_THAT_IGNORES_SIGTERM, worker_pid, 60))])
    wait_until(lambda: has_text(worker_pid))

    process.send_signal(signal.SIGTERM)
    time.sleep(0.5)
    process.send_signal(signal.SIGINT)
    process.communicate(timeout=30)

    assert process.returncode == 128 + signal.SIGTERM
    wait_until(lambda: not is_running(worker_pid))


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no process groups that can be stopped')
def test_a_gate_that_ends_leaves_no_worker_behind(tmp_path):
    worker_pid = tmp_path / 'worker'

    status, _ = run_ci([('leaves a worker', python(LEAVE_A_WORKER_THAT_IGNORES_SIGTERM, worker_pid, 0))])

    assert status == 0
    wait_until(lambda: not is_running(worker_pid))


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows can not send these signals to one process')
def test_an_interrupt_shows_what_every_gate_has_printed(tmp_path):
    ready = tmp_path / 'ready'
    red = 'import sys, time; from pathlib import Path; Path(sys.argv[1]).touch(); sys.exit("the red reason")'
    process = start_ci(
        [('hangs', python(f'print("so far", flush=True){SLEEP}', tmp_path / 'pid')), ('red', python(red, ready))]
    )
    wait_until(lambda: has_text(tmp_path / 'pid') and ready.exists())
    time.sleep(0.5)

    process.send_signal(signal.SIGINT)
    output, _ = process.communicate(timeout=30)

    assert 'Running: hangs, red\n' in output
    assert 'so far\n<== hangs: interrupted in ' in output
    assert 'the red reason\n<== red: FAILED (exit 1)' in output
