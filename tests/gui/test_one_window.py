"""A second double click brings the open window to the front."""

import subprocess
import sys
import warnings
from contextlib import contextmanager

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QDialog, QWidget  # noqa: E402

from moodle_dl import file_lock, main  # noqa: E402
from moodle_dl.core.run_lock import run_lock  # noqa: E402
from moodle_dl.core.session import Session  # noqa: E402
from moodle_dl.gui import one_window  # noqa: E402
from moodle_dl.gui.one_window import Window, WindowOfAFolder, bring_to_front  # noqa: E402
from moodle_dl.packaged_program import CHECK_BROWSER_OPTION  # noqa: E402
from tests.conftest import load_configured  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish  # noqa: E402
from tests.gui.isolation import with_an_own_profile  # noqa: E402
from tests.waiting import LIMIT_SECONDS, wait_until  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def new_place():
    "Another window, which gives its folder back at the end."
    places = []

    def make() -> WindowOfAFolder:
        places.append(WindowOfAFolder())
        return places[-1]

    yield make
    for place in places:
        place.leave()


def take_in_another_program(profile, folder, seconds_passed=0) -> subprocess.Popen:
    """
    It prints that it has asked, then whose window it is, and ends like a crash.
    @param seconds_passed: What its clock says after the first look
    """
    chosen = f'Path({str(folder)!r})' if folder else None
    program = with_an_own_profile(profile) + (
        'import os\n'
        'from PySide6.QtCore import QCoreApplication\n'
        'app = QCoreApplication([])\n'
        'import itertools, time, types\n'
        f'clock = itertools.chain([0], itertools.repeat({seconds_passed}))\n'
        'one_window.time = types.SimpleNamespace(monotonic=clock.__next__, sleep=time.sleep)\n'
        f'one_window.SECONDS_TO_ANSWER = {LIMIT_SECONDS}\n'
        'ask = one_window._ask_for_the_window\n'
        "one_window._ask_for_the_window = lambda name: (ask(name), print('asked', flush=True))[0]\n"
        'place = one_window.WindowOfAFolder()\n'
        f'print(place.take({chosen}).name, flush=True)\n'
        'os._exit(0)\n'
    )
    return subprocess.Popen([sys.executable, '-c', program], stdout=subprocess.PIPE, text=True)


@pytest.mark.parametrize('is_folder_chosen', [True, False])
def test_second_start_calls_the_open_window(qtbot, new_place, workdir, tmp_path, is_folder_chosen):
    folder = workdir if is_folder_chosen else None
    place = new_place()
    calls = []
    place.called.connect(lambda: calls.append('called'))
    assert place.take(folder) is Window.THIS_ONE

    second = take_in_another_program(tmp_path, folder)
    qtbot.waitUntil(lambda: second.poll() is not None, timeout=WAIT_MS)

    assert second.communicate()[0].split()[-1] == 'ANOTHER_ONE'
    assert calls == ['called']


def test_another_spelling_is_the_same_folder(new_place, workdir):
    (workdir / 'course').mkdir()
    new_place().take(workdir)

    assert not new_place().take_if_free(workdir / 'course' / '..')
    assert new_place().take_if_free(workdir / 'course')


def test_window_that_closes_makes_room_at_once(new_place, workdir):
    first = new_place()
    first.take(workdir)

    first.leave()

    assert new_place().take(workdir) is Window.THIS_ONE


def test_window_with_a_new_folder_leaves_the_old_one(new_place, tmp_path):
    first = new_place()
    first.take(tmp_path / 'one')
    first.take(tmp_path / 'two')

    assert new_place().take_if_free(tmp_path / 'one')
    assert not new_place().take_if_free(tmp_path / 'two')


def test_window_that_hangs_is_named(new_place, workdir, monkeypatch):
    # Nobody handles the events of the first one.
    new_place().take(workdir)
    let_qt_finish()
    monkeypatch.setattr(one_window, 'SECONDS_TO_ANSWER', 0.2)

    assert new_place().take(workdir) is Window.DOES_NOT_ANSWER


def test_window_that_still_starts_is_waited_for(qtbot, new_place, workdir, tmp_path):
    place = new_place()
    calls = []
    place.called.connect(lambda: calls.append('called'))
    place.take(workdir)
    # Longer than a window may need to answer
    second = take_in_another_program(tmp_path, workdir, seconds_passed=LIMIT_SECONDS + 1)
    assert second.stdout.readline().strip() == 'asked'

    qtbot.waitUntil(lambda: second.poll() is not None, timeout=WAIT_MS)

    assert second.communicate()[0].split()[-1] == 'ANOTHER_ONE'
    assert calls == ['called']


def test_window_that_never_starts_is_named(new_place, workdir, monkeypatch):
    new_place().take(workdir)
    monkeypatch.setattr(one_window, 'SECONDS_TO_START', 0.2)

    assert new_place().take(workdir) is Window.DOES_NOT_ANSWER


def test_folder_of_this_window_needs_no_answer(new_place, workdir):
    place = new_place()
    place.take(workdir)
    let_qt_finish()

    assert place.take(workdir / '..' / workdir.name) is Window.THIS_ONE
    assert not new_place().take_if_free(workdir)


def test_window_that_crashed_holds_up_nobody(new_place, workdir, tmp_path):
    crashed = take_in_another_program(tmp_path, workdir)
    assert crashed.communicate(timeout=LIMIT_SECONDS)[0].split()[-1] == 'THIS_ONE'
    assert list(one_window.folder_of_the_windows().iterdir())

    assert new_place().take(workdir) is Window.THIS_ONE


def test_crash_on_a_drive_without_locks_holds_up_nobody(new_place, workdir, monkeypatch):
    monkeypatch.setattr(one_window, 'SECONDS_TO_ANSWER', 0.2)
    monkeypatch.setattr(file_lock, '_try_to_lock', lambda _descriptor: file_lock._Result.NOT_SUPPORTED)
    left_behind = one_window.folder_of_the_windows() / f'{one_window._name_of(workdir)}.lock'
    left_behind.parent.mkdir()
    left_behind.touch()

    assert new_place().take(workdir) is Window.THIS_ONE


def test_without_a_place_for_the_lock_the_window_opens(new_place, workdir):
    one_window.folder_of_the_windows().write_text('a file, not a folder', encoding='utf-8')

    assert new_place().take(workdir) is Window.THIS_ONE


def test_open_window_does_not_hold_up_a_run(new_place, workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle)
    new_place().take(workdir)

    with run_lock(Session(opts, config)):
        pass

    assert [path.name for path in workdir.iterdir()] == ['config.json']


def test_minimised_window_comes_back(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.showMaximized()
    window.setWindowState(window.windowState() | Qt.WindowState.WindowMinimized)

    bring_to_front(window)

    assert not window.isMinimized()
    assert window.isMaximized()
    assert window.isVisible()


def test_question_of_the_window_stays_in_front(qtbot, monkeypatch):
    raised = []
    monkeypatch.setattr(QWidget, 'activateWindow', lambda widget: raised.append(widget))
    window = QWidget()
    qtbot.addWidget(window)
    window.show()
    question = QDialog(window)
    question.open()

    bring_to_front(window)

    assert raised == [question]
    question.close()


# --- The real program ---


@pytest.fixture
def double_click(tmp_path, monkeypatch):
    "Starts the program like the package does. Its windows write into a file what happens to them."
    profile = tmp_path
    of_the_user = ('HOME', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA')
    for name in (*of_the_user, 'XDG_STATE_HOME', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME'):
        monkeypatch.setenv(name, str(profile))
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    program = with_an_own_profile(profile) + (
        'from moodle_dl.gui import app\n'
        'from moodle_dl.gui.main_window import MainWindow\n'
        'def write_down(word):\n'
        "    with open(profile / 'events.txt', 'a', encoding='utf-8') as file:\n"
        "        file.write(word + '\\n')\n"
        f'one_window.SECONDS_TO_ANSWER = one_window.SECONDS_TO_START = {LIMIT_SECONDS}\n'
        "app.bring_to_front = lambda _window: write_down('front')\n"
        # A window with this message would wait for a click.
        "app.tell_that_no_window_answers = lambda _parent: write_down('no-answer')\n"
        'show_event = MainWindow.showEvent\n'
        'def showEvent(self, event):\n'
        '    show_event(self, event)\n'
        "    write_down('open')\n"
        'MainWindow.showEvent = showEvent\n'
        'from moodle_dl.main import start_window_program\n'
        'start_window_program()\n'
    )

    @contextmanager
    def start(*args):
        with open(profile / 'errors.txt', 'a', encoding='utf-8') as errors:
            process = subprocess.Popen([sys.executable, '-c', program, *args], stderr=errors)
        try:
            yield process
        finally:
            process.kill()
            process.wait()

    def events() -> list[str]:
        path = profile / 'events.txt'
        return path.read_text(encoding='utf-8').split() if path.exists() else []

    start.events = events
    start.profile = profile
    return start


def test_two_fast_double_clicks_open_one_window(double_click):
    with double_click() as one, double_click() as other:
        wait_until(lambda: one.poll() is not None or other.poll() is not None)
        ended, open_one = (one, other) if one.poll() is not None else (other, one)
        # It shows its window before it handles a call.
        wait_until(lambda: len(double_click.events()) >= 2 or open_one.poll() is not None)

        errors = (double_click.profile / 'errors.txt').read_text(encoding='utf-8')
        assert double_click.events() == ['open', 'front'], errors
        assert ended.returncode == 0, errors
        assert open_one.poll() is None, errors
        assert 'Traceback' not in errors
    # Neither a folder nor a memory of one
    assert not (double_click.profile / 'home').exists()


def test_with_a_path_the_program_opens_exactly_this_folder(double_click, workdir):
    with double_click('--path', str(workdir)) as process:
        wait_until(lambda: double_click.events() == ['open'])
        assert process.poll() is None

    settings = double_click.profile / 'qt-settings.ini'
    assert not settings.exists() or 'folders' not in settings.read_text(encoding='utf-8')


def test_the_log_of_a_double_click_lies_in_the_profile(double_click):
    with double_click():
        wait_until(lambda: double_click.events() == ['open'])

    logs = [path.relative_to(double_click.profile) for path in double_click.profile.rglob('MoodleDL.log')]
    assert len(logs) == 1


def test_check_of_the_built_in_browser_asks_for_no_folder(monkeypatch):
    def end():
        raise SystemExit(0)

    monkeypatch.setattr(sys, 'argv', ['Moodle-DL-GUI', CHECK_BROWSER_OPTION])
    monkeypatch.setattr('moodle_dl.gui.browser_check.run_browser_check', end)
    monkeypatch.setattr(main, '_run_program', lambda *_: pytest.fail('The program has started'))

    with pytest.raises(SystemExit) as raised:
        main.start_window_program()

    assert raised.value.code == 0


@pytest.mark.parametrize('number', range(5))
def test_trace_of_the_old_program(tmp_path, monkeypatch, number):
    of_the_user = ('HOME', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA')
    for name in (*of_the_user, 'XDG_STATE_HOME', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME'):
        monkeypatch.setenv(name, str(tmp_path))
    program = with_an_own_profile(tmp_path) + (
        'import faulthandler, os, sys, time, moodle_dl.gui\n'
        'from tests.gui import old_one_window as old\n'
        "sys.modules['moodle_dl.gui.one_window'] = moodle_dl.gui.one_window = old\n"
        "old.folder_of_the_locks = lambda: profile / 'locks'\n"
        "file = open(profile / f'trace-{os.getpid()}.txt', 'a', encoding='utf-8')\n"
        'def trace(text):\n'
        "    file.write(f'{time.time() % 1000:.3f} {text}; ')\n"
        '    file.flush()\n'
        'ask = old._ask_for_the_window\n'
        'def traced_ask(name, seconds):\n'
        '    began = time.time()\n'
        '    answer = ask(name, seconds)\n'
        "    trace(f'asked {time.time() - began:.3f} s: {answer.name}')\n"
        '    return answer\n'
        'old._ask_for_the_window = traced_ask\n'
        'take = old.WindowOfAFolder.take\n'
        'def traced_take(self, folder):\n'
        '    result = take(self, folder)\n'
        "    trace(f'took {result.name}')\n"
        '    return result\n'
        'old.WindowOfAFolder.take = traced_take\n'
        'from moodle_dl.gui import app\n'
        "app.tell_that_no_window_answers = lambda _parent: trace('no answer')\n"
        'def come_to_front(window):\n'
        "    trace('front')\n"
        '    window.close()\n'
        "    trace('closed')\n"
        'app.bring_to_front = come_to_front\n'
        'faulthandler.dump_traceback_later(12, file=file, exit=True)\n'
        "trace('imported')\n"
        'import atexit\n'
        "atexit.register(lambda: trace('ends'))\n"
        'from moodle_dl.main import start_window_program\n'
        'start_window_program()\n'
    )
    processes = [subprocess.Popen([sys.executable, '-c', program], stderr=subprocess.PIPE, text=True) for _ in range(2)]
    results = [(process.communicate()[1][-600:], process.returncode) for process in processes]
    traces = [path.read_text(encoding='utf-8')[:2500] for path in tmp_path.glob('trace-*.txt')]
    warnings.warn(f'TRACE {number} {results} {traces}', stacklevel=1)
