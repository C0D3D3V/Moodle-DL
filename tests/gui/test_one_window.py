"""A second double click brings the open window to the front."""

import subprocess
import sys
from contextlib import contextmanager

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtNetwork import QLocalServer  # noqa: E402
from PySide6.QtWidgets import QDialog, QWidget  # noqa: E402

from moodle_dl import file_lock, main  # noqa: E402
from moodle_dl.core.run_lock import run_lock  # noqa: E402
from moodle_dl.core.session import Session  # noqa: E402
from moodle_dl.gui import one_window  # noqa: E402
from moodle_dl.gui.one_window import Window, WindowOfAFolder, bring_to_front  # noqa: E402
from moodle_dl.packaged_program import CHECK_BROWSER_OPTION  # noqa: E402
from tests.conftest import load_configured  # noqa: E402
from tests.gui.helpers import WAIT_MS  # noqa: E402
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


def take_in_another_program(profile, folder) -> subprocess.Popen:
    "It prints whose window it is, and ends like a crash."
    chosen = f'Path({str(folder)!r})' if folder else None
    program = with_an_own_profile(profile) + (
        'import os\n'
        'from PySide6.QtCore import QCoreApplication\n'
        'app = QCoreApplication([])\n'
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

    assert second.communicate()[0].split() == ['ANOTHER_ONE']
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
    monkeypatch.setattr(one_window, 'SECONDS_TO_ANSWER', 0.2)

    assert new_place().take(workdir) is Window.DOES_NOT_ANSWER


def test_window_that_crashed_holds_up_nobody(new_place, workdir, tmp_path):
    crashed = take_in_another_program(tmp_path, workdir)
    assert crashed.communicate(timeout=LIMIT_SECONDS)[0].split() == ['THIS_ONE']
    assert list((tmp_path / 'locks').iterdir())

    assert new_place().take(workdir) is Window.THIS_ONE


def test_crash_on_a_drive_without_locks_holds_up_nobody(new_place, workdir, monkeypatch):
    monkeypatch.setattr(one_window, 'SECONDS_TO_ANSWER', 0.2)
    monkeypatch.setattr(file_lock, '_try_to_lock', lambda _descriptor: file_lock._Result.NOT_SUPPORTED)
    left_behind = one_window.folder_of_the_locks() / f'{one_window._name_of(workdir)}.lock'
    left_behind.parent.mkdir()
    left_behind.touch()

    assert new_place().take(workdir) is Window.THIS_ONE


def test_without_a_place_for_the_lock_the_window_opens(new_place, workdir):
    one_window.folder_of_the_locks().write_text('a file, not a folder', encoding='utf-8')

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
def double_click(tmp_path, workdir, monkeypatch):
    "Starts the program like the package does. The window writes into a file what happens to it."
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
        'def come_to_front(window):\n'
        "    write_down('front')\n"
        '    window.close()\n'
        'app.bring_to_front = come_to_front\n'
        "app.tell_that_no_window_answers = lambda _parent: write_down('no-answer')\n"
        'import time, os\n'
        'def trace(text):\n'
        "    with open(profile / f'trace-{os.getpid()}.txt', 'a', encoding='utf-8') as file:\n"
        "        file.write(f'{time.time():.3f} {text}\\n')\n"
        'ask = one_window._ask_for_the_window\n'
        'def traced_ask(name, seconds):\n'
        '    began = time.time()\n'
        '    answer = ask(name, seconds)\n'
        "    trace(f'asked at {began:.3f} for {seconds:.3f} s: {answer}')\n"
        '    return answer\n'
        'one_window._ask_for_the_window = traced_ask\n'
        'take = one_window.WindowOfAFolder.take\n'
        'def traced_take(self, folder):\n'
        "    self.called.connect(lambda: trace('called'))\n"
        '    result = take(self, folder)\n'
        "    trace(f'took: {result}')\n"
        '    return result\n'
        'one_window.WindowOfAFolder.take = traced_take\n'
        "trace('imported')\n"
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
        process = subprocess.Popen([sys.executable, '-c', program, *args], stderr=subprocess.PIPE, text=True)
        try:
            yield process
        finally:
            process.kill()
            process.communicate()

    def events() -> list[str]:
        path = profile / 'events.txt'
        return path.read_text(encoding='utf-8').split() if path.exists() else []

    start.events = events
    start.profile = profile
    yield start
    # The programs were killed.
    for folder in (None, workdir):
        QLocalServer.removeServer(one_window._name_of(folder))


@pytest.mark.parametrize('_round', range(6))
def test_two_fast_double_clicks_open_one_window(double_click, _round):
    with double_click() as first, double_click() as second:
        wait_until(lambda: first.poll() is not None or second.poll() is not None)
        wait_until(lambda: None not in (first.poll(), second.poll()) or 'open' in double_click.events()[1:])

    traces = {path.name: path.read_text(encoding='utf-8') for path in double_click.profile.glob('trace-*.txt')}
    assert double_click.events() == ['open', 'front'], traces
    # Neither a folder nor a memory of one
    assert not (double_click.profile / 'Moodle-DL').exists()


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
