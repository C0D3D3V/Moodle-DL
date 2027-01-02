"""The quality gate scripts/ci.py, run in a subprocess with small programs in place of ruff, pytest and so on."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.waiting import LIMIT_SECONDS, wait_until

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import ci  # noqa: E402

POSIX_SIGNALS = [getattr(signal, name) for name in ('SIGINT', 'SIGTERM', 'SIGHUP', 'SIGQUIT') if hasattr(signal, name)]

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
time.sleep(30)
"""
START_A_WORKER = f"""
import subprocess, sys
subprocess.run([sys.executable, '-c', {SLEEP!r}, sys.argv[1]])
"""
IGNORE_SIGTERM_AND_START_A_WORKER = f"""
import signal, subprocess, sys, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
# The worker inherits that and ignores the signal too.
subprocess.Popen([sys.executable, '-c', {SLEEP!r}, sys.argv[1]])
signal.signal(signal.SIGTERM, lambda *_: Path(sys.argv[1] + ' was asked to end').touch())
while not Path(sys.argv[1]).exists():
    time.sleep(0.01)
Path(sys.argv[1] + ' and its gate run').touch()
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
QT_CRASH_WHILE_PYTHON_ENDS = """
import threading
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication
class Endless(QThread):
    def run(self):
        threading.Event().wait()
def test_passes():
    global app, thread
    app = QApplication(['tests', '-platform', 'offscreen'])
    # Python deletes the application at its end, and that the thread. Qt aborts if a deleted thread still runs.
    thread = Endless(app)
    thread.start()
"""
WORKERS = ci.workers(at_most=2)


def python(code: str, *args) -> list[str]:
    return [sys.executable, '-c', code, *map(str, args)]


_started = []


@pytest.fixture(autouse=True)
def stop_started_runs():
    yield
    while _started:
        process = _started.pop()
        if process.poll() is None:
            process.terminate()
            process.communicate()


def start_ci(gates: list[tuple[str, list[str]]], *flags: str, fixes=(), env=None, ignored=()) -> subprocess.Popen:
    code = (
        'import signal, sys, ci;'
        # Background jobs and nohup ignore signals, and children inherit that.
        f'[signal.signal(number, signal.SIG_DFL) for number in {[int(number) for number in POSIX_SIGNALS]}];'
        f'[signal.signal(number, signal.SIG_IGN) for number in {[int(number) for number in ignored]}];'
        'ci.SECONDS_TO_STOP = 1.5;'
        f'ci.gates = lambda fast: [ci.Gate(*gate) for gate in {gates!r}];'
        f'ci.FIXES = [ci.Gate(*fix) for fix in {list(fixes)!r}];'
        'sys.exit(ci.main())'
    )
    process = subprocess.Popen(
        python(code, *flags),
        env={**os.environ, **(env or {}), 'PYTHONPATH': str(SCRIPTS)},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    _started.append(process)
    return process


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


def is_collected(pid_file: Path) -> bool:
    "True as soon as the parent of an ended process has asked for the exit status."
    try:
        os.kill(int(pid_file.read_text()), 0)
    except ProcessLookupError:
        return True
    return False


def assert_soon_stopped(*pid_files: Path) -> None:
    # Clearly shorter than SLEEP, or a process that was left behind would end by itself in time.
    wait_until(lambda: not any(is_running(path) for path in pid_files), limit_seconds=10)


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
    fast = [
        'ruff check',
        'ruff format --check',
        'import layers',
        'writing style',
        'config reference',
        'translations (core)',
        'tests (without GUI)',
    ]

    assert [gate.name for gate in ci.gates(fast=True)] == fast
    assert [gate.name for gate in ci.gates(fast=False)] == [*fast, 'tests (GUI)', 'translations']


def test_the_two_test_gates_run_all_tests_and_get_no_environment_of_their_own():
    gates = {gate.name: gate for gate in ci.gates(fast=False)}
    without_gui, gui = gates['tests (without GUI)'], gates['tests (GUI)']

    assert without_gui.command == [*ci.PYTEST, *ci.workers(ci.MAX_TEST_WORKERS), '-m', 'not gui']
    assert gui.command == [*ci.PYTEST, *ci.workers(ci.MAX_GUI_TEST_WORKERS), '-m', 'gui']
    assert without_gui.env == gui.env == {}


def test_the_ruff_gates_only_check():
    commands = [gate.command for gate in ci.gates(fast=True)[:2]]

    assert commands == [['ruff', 'check'], ['ruff', 'format', '--check']]


def test_gates_run_at_the_same_time(tmp_path):
    first, second = tmp_path / 'first', tmp_path / 'second'

    status, output = run_ci(
        [('one', python(WAIT_FOR_FILE, first, second)), ('two', python(WAIT_FOR_FILE, second, first))]
    )

    assert status == 0
    assert output.endswith('All gates passed.\n')


def test_a_failed_gate_names_itself_and_shows_its_output():
    first = python('print("first output")')
    red = python('import sys; print("what is wrong"); sys.exit("and why")')

    status, output = run_ci([('first', first), ('red', red), ('green', python('print("green output")'))])

    assert status == 1
    order = ['first output', '<== first: ok', '==> red:', 'what is wrong', '<== red: FAILED (exit 1)']
    order += ['green output', '<== green: ok', 'Failed gates: red\n']
    positions = [output.rindex(text) for text in order]
    assert positions == sorted(positions)
    assert '\nand why\n' in output


def test_the_output_keeps_the_usual_order_if_a_later_gate_ends_first(monkeypatch, capsys):
    ended = []
    deadline = time.monotonic() + LIMIT_SECONDS

    class GateRunInTheOtherOrder(ci.GateRun):
        def update(self):
            assert time.monotonic() < deadline, 'The gates never end'
            if self.gate.name == 'first' and 'second' not in ended:
                return
            super().update()
            if self.status is not None:
                ended.append(self.gate.name)

    monkeypatch.setattr(ci, 'GateRun', GateRunInTheOtherOrder)
    gates = [ci.Gate(name, python(f'print("output of the {name}")')) for name in ('first', 'second')]

    ci.run_at_the_same_time(gates, os.environ, signals=SimpleNamespace(received=None))

    output = capsys.readouterr().out
    assert ended[0] == 'second'
    assert output.index('\noutput of the first') < output.index('\noutput of the second')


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
    write = 'import sys; open(sys.argv[1], "a").write(sys.argv[2])'
    fixes = [('format', python(write, log, 'a')), ('fix', python(write, log, 'b'))]

    status, output = run_ci([('check', python(write, log, 'c'))], '--fix', fixes=fixes)

    assert status == 0
    assert log.read_text() == 'abc'
    started_together = [line for line in output.splitlines() if line.startswith('Running: ')]
    assert started_together == ['Running: format', 'Running: fix', 'Running: check']


def test_the_gates_get_no_pytest_options_of_the_user_and_open_no_windows(monkeypatch):
    monkeypatch.delenv('QT_QPA_PLATFORM', raising=False)
    show = python('import os; print("seen:", os.environ.get("PYTEST_ADDOPTS"), os.environ["QT_QPA_PLATFORM"])')

    _, output = run_ci([('tests', show)], env={'PYTEST_ADDOPTS': '-k nothing'})

    assert 'seen: None offscreen' in output


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no SIGCHLD')
def test_a_red_gate_is_red_if_the_caller_ignores_the_end_of_children():
    status, output = run_ci([('red', python('import sys; sys.exit(3)'))], ignored=[signal.SIGCHLD])

    assert status == 1
    assert '<== red: FAILED (exit 3)' in output


@pytest.mark.parametrize('options', [[], WORKERS], ids=['one process', 'workers'])
def test_a_crash_after_the_last_test_is_red(tmp_path, options):
    result = run_tests_like_the_gate(tmp_path, options, test_crash=CRASH_AFTER_THE_LAST_TEST)

    assert '1 passed' in result.stdout
    assert result.returncode != 0


@pytest.mark.gui
def test_a_worker_that_crashes_in_qt_while_it_ends_is_red(tmp_path):
    pytest.importorskip('PySide6')

    result = run_tests_like_the_gate(tmp_path, WORKERS, test_crash=QT_CRASH_WHILE_PYTHON_ENDS)

    assert '1 passed' in result.stdout
    assert 'Test workers that did not end normally: gw' in result.stdout
    assert result.returncode == 1


def test_a_worker_that_is_lost_in_the_last_hook_is_red(tmp_path):
    files = {'conftest': CRASH_IN_THE_LAST_HOOK, 'test_one': 'def test_passes(): pass'}

    result = run_tests_like_the_gate(tmp_path, WORKERS, **files)

    assert result.returncode == 1
    assert 'Test workers that did not end normally: gw' in result.stdout


def test_workers_that_end_normally_are_green(tmp_path):
    result = run_tests_like_the_gate(tmp_path, WORKERS, test_one='def test_passes(): pass')

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows can not send these signals to one process')
@pytest.mark.parametrize('sent_signal', POSIX_SIGNALS)
def test_an_interrupted_run_leaves_no_gate_behind(tmp_path, sent_signal):
    gate_pid, worker_pid = tmp_path / 'gate', tmp_path / 'worker'
    process = start_ci([('gate', python(SLEEP, gate_pid)), ('with worker', python(START_A_WORKER, worker_pid))])
    wait_until(lambda: has_text(gate_pid) and has_text(worker_pid))

    process.send_signal(sent_signal)
    output, _ = process.communicate(timeout=LIMIT_SECONDS)

    assert process.returncode == 128 + sent_signal
    assert 'Interrupted' in output
    assert_soon_stopped(gate_pid, worker_pid)


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows can not send these signals to one process')
def test_a_second_signal_does_not_save_processes_that_ignore_the_first(tmp_path):
    worker_pid = tmp_path / 'worker'
    process = start_ci([('stubborn', python(IGNORE_SIGTERM_AND_START_A_WORKER, worker_pid, 30))])
    wait_until(lambda: has_text(worker_pid) and (tmp_path / 'worker and its gate run').exists())

    process.send_signal(signal.SIGTERM)
    wait_until((tmp_path / 'worker was asked to end').exists)
    process.send_signal(signal.SIGINT)
    process.communicate(timeout=LIMIT_SECONDS)

    assert process.returncode == 128 + signal.SIGTERM
    assert_soon_stopped(worker_pid)


@pytest.mark.skipif(not hasattr(os, 'waitid'), reason='Needs Python 3.13 on macOS, not possible on Windows')
def test_a_gate_that_ends_leaves_no_worker_behind(tmp_path):
    worker_pid = tmp_path / 'worker'

    status, _ = run_ci([('leaves a worker', python(IGNORE_SIGTERM_AND_START_A_WORKER, worker_pid, 0))])

    assert status == 0
    assert_soon_stopped(worker_pid)


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows can not send these signals to one process')
def test_an_interrupt_shows_what_every_gate_has_printed(tmp_path):
    red = 'import os, sys; open(sys.argv[1], "w").write(str(os.getpid())); sys.exit("the red reason")'
    process = start_ci(
        [
            ('hangs', python(f'print("so far", flush=True){SLEEP}', tmp_path / 'pid')),
            ('red', python(red, tmp_path / 'red')),
        ]
    )
    wait_until(lambda: has_text(tmp_path / 'pid') and has_text(tmp_path / 'red'))
    wait_until(lambda: is_collected(tmp_path / 'red'))

    process.send_signal(signal.SIGINT)
    output, _ = process.communicate(timeout=LIMIT_SECONDS)

    assert 'Running: hangs, red\n' in output
    assert 'so far\n<== hangs: interrupted in ' in output
    assert 'the red reason\n<== red: FAILED (exit 1)' in output


@pytest.mark.skipif(not hasattr(os, 'waitid'), reason='Needs Python 3.13 on macOS, not possible on Windows')
def test_only_groups_whose_id_can_not_be_used_again_get_a_signal(tmp_path, monkeypatch):
    send_signal = os.killpg
    signalled = []

    def record(group, number):
        # Raises ChildProcessError if the process was already collected.
        os.waitid(os.P_PID, group, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        signalled.append(group)
        send_signal(group, number)

    monkeypatch.setattr(os, 'killpg', record)
    monkeypatch.setattr(ci, 'SECONDS_TO_STOP', 0.5)
    pid_file = tmp_path / 'pid'
    runs = [
        ci.GateRun(ci.Gate('quick', python('')), os.environ),
        ci.GateRun(ci.Gate('stubborn', python(IGNORE_SIGTERM_AND_START_A_WORKER, pid_file, 30)), os.environ),
    ]
    wait_until(lambda: has_text(pid_file) and runs[0].has_ended())

    ci.stop(runs)
    signals_until_the_end = len(signalled)
    for run in runs:
        run.kill()

    assert len(set(signalled)) == 2
    assert len(signalled) == signals_until_the_end


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no SIGHUP')
def test_an_ignored_hangup_does_not_stop_the_gates(tmp_path):
    ready, go_on = tmp_path / 'ready', tmp_path / 'go_on'
    process = start_ci([('waits', python(WAIT_FOR_FILE, ready, go_on))], ignored=[signal.SIGHUP])
    wait_until(ready.exists)

    process.send_signal(signal.SIGHUP)
    # A signal reaches the process before it can notice the end of the gate.
    go_on.touch()
    process.communicate(timeout=LIMIT_SECONDS)

    assert process.returncode == 0


def test_an_error_while_the_gates_start_leaves_no_gate_running(monkeypatch):
    started = []

    class GateRunThatFailsForTheSecondGate(ci.GateRun):
        def __init__(self, gate, env):
            if started:
                raise OSError('no space left')
            super().__init__(gate, env)
            started.append(self)

    monkeypatch.setattr(ci, 'GateRun', GateRunThatFailsForTheSecondGate)
    gates = [ci.Gate(name, python('import time; time.sleep(30)')) for name in ('one', 'two')]

    with pytest.raises(OSError, match='no space left'):
        ci.run_at_the_same_time(gates, os.environ, signals=None)

    assert started[0].status == 'interrupted'
