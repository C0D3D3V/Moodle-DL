"""The window that opens if the GUI can not start and nobody sees the output of the program."""

import os
import sys

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QLabel, QPushButton  # noqa: E402

from moodle_dl.gui import open_link as open_link_module  # noqa: E402
from moodle_dl.gui.open_link import open_link  # noqa: E402
from moodle_dl.gui.start_error import StartErrorDialog  # noqa: E402
from moodle_dl.version import __version__  # noqa: E402
from tests.conftest import run_cli, write_config  # noqa: E402
from tests.gui.helpers import let_qt_finish, shot  # noqa: E402
from tests.gui.isolation import with_an_own_profile  # noqa: E402
from tests.waiting import wait_until  # noqa: E402

pytestmark = pytest.mark.gui

LONG_PATH = 'D:\\Studium\\' + 'Einfuehrung_in_die_Programmierung_und_Softwaretechnik\\' * 4 + 'Moodle'
NOBODY_SEES_THE_OUTPUT = 'import sys; sys.stdin = sys.stdout = sys.stderr = None\n'
# In place of the user, who reads the window and closes it.
WRITE_DOWN_THE_WINDOW = """
from pathlib import Path
from moodle_dl.gui.start_error import StartErrorDialog
StartErrorDialog.exec = lambda self: Path({path!r}).write_text(self.details.toPlainText(), encoding='utf-8')
"""


@pytest.fixture
def open_dialog(qtbot):
    def open_it(reason=f'"{LONG_PATH}" is not a valid path.', log_path=f'{LONG_PATH}\\MoodleDL.log'):
        dialog = StartErrorDialog(reason, log_path)
        qtbot.addWidget(dialog)
        dialog.show()
        let_qt_finish()
        return dialog

    return open_it


@pytest.fixture
def start_gui(tmp_path, monkeypatch):
    "Starts the GUI as another program, in a profile of its own. Returns the result and the text of the window."
    for name in ('HOME', 'XDG_STATE_HOME', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'LOCALAPPDATA', 'APPDATA'):
        monkeypatch.setenv(name, str(tmp_path / 'profile'))
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')

    def start(*args, prepare=''):
        path = tmp_path / 'window.txt'
        prepare = WRITE_DOWN_THE_WINDOW.format(path=str(path)) + prepare
        result = run_cli('--gui', *args, prepare=prepare)
        return result, path.read_text(encoding='utf-8') if path.exists() else None

    return start


def test_text_to_report_is_complete(open_dialog):
    dialog = open_dialog()

    text = dialog.details.toPlainText()

    assert f'"{LONG_PATH}" is not a valid path.' in text
    assert f'The log has more details: {LONG_PATH}\\MoodleDL.log' in text
    assert f'Moodle-DL {__version__}, ' in text


def test_without_a_log_none_is_named(open_dialog):
    dialog = open_dialog('Disk full', None)

    assert 'log' not in dialog.details.toPlainText()


def test_reason_is_shown_as_plain_text(open_dialog):
    dialog = open_dialog('<b>course</b>', None)

    assert '<b>course</b>' in dialog.details.toPlainText()


@pytest.mark.parametrize('key', [Qt.Key.Key_Return, Qt.Key.Key_Escape])
def test_keyboard_closes_the_window_also_from_the_text(open_dialog, qtbot, key):
    dialog = open_dialog()
    dialog.details.setFocus()

    qtbot.keyClick(dialog.details, key)

    assert not dialog.isVisible()


@pytest.mark.parametrize('font', ['normal_font', 'large_font'])
def test_window_fits_into_a_small_screen(font, german, open_dialog, request):
    if font == 'large_font':
        request.getfixturevalue(font)

    dialog = open_dialog()

    shot(dialog, f'start_error_{font}')
    assert dialog.width() <= 800
    assert dialog.height() <= 600
    assert dialog.accessibleName() == 'Moodle-DL konnte nicht starten'
    for widget in [*dialog.findChildren(QLabel), *dialog.findChildren(QPushButton), dialog.details]:
        assert dialog.rect().contains(widget.geometry()), widget
    assert dialog.details.height() >= 4 * dialog.details.fontMetrics().lineSpacing()


def test_link_leads_to_the_issues(open_dialog, monkeypatch):
    opened = []
    monkeypatch.setattr('moodle_dl.gui.start_error.open_link', opened.append)
    dialog = open_dialog()

    dialog.findChild(QLabel, 'issues_link').linkActivated.emit('https://example.org/issues')

    assert opened == ['https://example.org/issues']


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Other systems open links without a program of ours')
def test_browser_gets_no_libraries_of_the_package(qapp, tmp_path, monkeypatch):
    opener, output = tmp_path / 'xdg-open', tmp_path / 'opened'
    opener.write_text(
        f'#!/bin/sh\necho "$1 [$LD_LIBRARY_PATH] $SOME_NAME" > "{output}.new"\nmv "{output}.new" "{output}"\n'
    )
    opener.chmod(0o755)
    monkeypatch.setattr(open_link_module.shutil, 'which', lambda name: str(opener))
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(tmp_path / 'package'), raising=False)
    monkeypatch.setenv('LD_LIBRARY_PATH', str(tmp_path / 'package'))
    monkeypatch.setenv('SOME_NAME', 'stays')

    assert open_link('https://example.org/a?b=1&c=2')

    wait_until(output.exists)
    assert output.read_text() == 'https://example.org/a?b=1&c=2 [] stays\n'


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Other systems open links without a program of ours')
def test_a_browser_that_can_not_start_is_noticed(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(open_link_module.shutil, 'which', lambda name: str(tmp_path / 'gone'))
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(tmp_path / 'package'), raising=False)

    assert open_link('https://example.org') is False


def test_gui_starts_without_a_console(start_gui, fake_moodle, workdir, tmp_path):
    write_config(workdir, fake_moodle)
    started = """
import logging
from PySide6.QtWidgets import QApplication
def log_windows():
    logging.info('open windows: %s', [type(widget).__name__ for widget in QApplication.topLevelWidgets()])
    return 0
QApplication.exec = staticmethod(log_windows)
"""

    result, window = start_gui(
        '--path', str(workdir), prepare=with_an_own_profile(tmp_path) + started + NOBODY_SEES_THE_OUTPUT
    )

    assert result.returncode == 0
    assert window is None
    assert "'MainWindow'" in (workdir / 'MoodleDL.log').read_text(encoding='utf-8')


def test_wrong_folder_opens_the_window(start_gui, tmp_path):
    gone = str(tmp_path / 'gone')

    result, window = start_gui('--path', gone, prepare=NOBODY_SEES_THE_OUTPUT)

    assert result.returncode == 2
    assert f'"{gone}" is not a valid path' in window
    assert os.path.join(str(tmp_path / 'profile'), '') in window


def test_crash_opens_the_window_without_secrets(start_gui, workdir):
    crash = """
import moodle_dl.gui.app
from moodle_dl.censoring import register_secret
def crash(opts):
    register_secret('0123456789abcdef')
    raise RuntimeError('refused: https://moodle.example.org/a.php?token=fedcba987654 and 0123456789abcdef')
moodle_dl.gui.app.create_app = crash
"""

    result, window = start_gui('--path', str(workdir), prepare=crash + NOBODY_SEES_THE_OUTPUT)

    log = (workdir / 'MoodleDL.log').read_text(encoding='utf-8')
    assert result.returncode == 1
    assert 'RuntimeError: refused: ' in window
    assert 'Traceback' in log
    for secret in ('0123456789abcdef', 'fedcba987654'):
        assert secret not in window + log


def test_mistyped_option_does_not_show_its_value(start_gui):
    arguments = ['--pasword=geheim1', '--tokn', 'geheim2']
    _, window_for_a_switch = start_gui('--verbose=geheim3', prepare=NOBODY_SEES_THE_OUTPUT)

    _, window = start_gui(*arguments, prepare=NOBODY_SEES_THE_OUTPUT)

    assert '--pasword=...' in window
    assert '--tokn' in window
    assert 'geheim' not in window + window_for_a_switch


def test_first_error_stays_in_the_log_if_the_window_fails_too(start_gui, workdir):
    crash = """
import moodle_dl.gui.app, moodle_dl.gui.start_error
def crash(*args): raise RuntimeError(f'failed with {len(args)}')
moodle_dl.gui.app.create_app = moodle_dl.gui.start_error.show_start_error = crash
"""
    # The last resort on Windows would wait for a click.
    crash += "if sys.platform == 'win32':\n    import ctypes; ctypes.windll.user32.MessageBoxW = lambda *args: 1\n"

    result, _ = start_gui('--path', str(workdir), prepare='import sys\n' + crash + NOBODY_SEES_THE_OUTPUT)

    log = (workdir / 'MoodleDL.log').read_text(encoding='utf-8')
    assert result.returncode == 1
    assert log.index('RuntimeError: failed with 1') < log.index('RuntimeError: failed with 2')


def test_package_without_a_terminal_opens_the_window(start_gui, tmp_path):
    "As on macOS and Linux after a double click: there is an output, but nobody finds it."
    package = f"import sys; sys.frozen, sys._MEIPASS = True, {str(tmp_path / 'package')!r}\n"

    result, window = start_gui('--path', str(tmp_path / 'gone'), prepare=package)

    assert result.returncode == 2
    assert 'is not a valid path' in window


def test_missing_library_is_named_instead_of_a_wrong_advice(start_gui, workdir):
    crash = """
import moodle_dl.gui.app
def crash(opts): raise ImportError('libEGL.so.1: cannot open shared object file')
moodle_dl.gui.app.create_app = crash
"""

    with_console, _ = start_gui('--path', str(workdir), prepare=crash)
    _, window = start_gui('--path', str(workdir), prepare=crash + NOBODY_SEES_THE_OUTPUT)

    assert 'libEGL.so.1' in with_console.stderr
    assert 'pip install' not in with_console.stderr
    assert 'libEGL.so.1' in window


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows shows a message of Qt that waits for a click')
def test_reason_is_logged_if_qt_ends_the_program(start_gui, workdir, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'no-such-platform')

    result, _ = start_gui('--path', str(workdir), prepare=NOBODY_SEES_THE_OUTPUT)

    assert result.returncode != 0
    log = (workdir / 'MoodleDL.log').read_text(encoding='utf-8')
    assert 'no-such-platform' in log
    assert 'Qt (' in log


def test_errors_of_the_running_gui_are_logged(start_gui, fake_moodle, workdir):
    write_config(workdir, fake_moodle)
    errors = """
import threading
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
def fail(place): raise RuntimeError(f'error in a {place}')
def run():
    thread = threading.Thread(target=fail, args=['thread'])
    thread.start()
    thread.join()
    QTimer.singleShot(0, lambda: fail('slot'))
    QApplication.processEvents()
    return 0
QApplication.exec = staticmethod(run)
"""

    start_gui('--path', str(workdir), prepare=errors + NOBODY_SEES_THE_OUTPUT)

    log = (workdir / 'MoodleDL.log').read_text(encoding='utf-8')
    assert 'RuntimeError: error in a thread' in log
    assert 'RuntimeError: error in a slot' in log


def test_with_a_console_the_error_stands_there_and_no_window_opens(start_gui, workdir):
    crash = 'import moodle_dl.gui.app\nmoodle_dl.gui.app.create_app = None\n'

    result, window = start_gui('--path', str(workdir), prepare=crash)

    assert result.returncode == 1
    assert 'TypeError' in result.stderr
    assert window is None
