"""Fixtures of the GUI tests. They import Qt when they run, because this file is also read without PySide6."""

import os
import sys

import pytest

from tests.conftest import make_opts, write_config
from tests.fake_moodle import resource_module, section
from tests.gui.helpers import WAIT_MS

if sys.platform == 'win32':
    # The offscreen platform finds no fonts on Windows by itself and draws boxes in place of letters.
    os.environ.setdefault('QT_QPA_FONTDIR', os.path.join(os.environ['WINDIR'], 'Fonts'))


@pytest.fixture(autouse=True)
def isolated_qt_settings(tmp_path, monkeypatch):
    "Keep QSettings (for example the window geometry) out of the real profile and out of other tests that run now."
    from PySide6.QtCore import QSettings, QStandardPaths

    def settings_of_this_test(*_):
        return QSettings(str(tmp_path / 'qt-settings.ini'), QSettings.Format.IniFormat)

    monkeypatch.setattr('moodle_dl.gui.gui_settings.QSettings', settings_of_this_test)
    QStandardPaths.setTestModeEnabled(True)
    yield
    QStandardPaths.setTestModeEnabled(False)


@pytest.fixture(autouse=True)
def theme(qapp):
    "The look that the user sees, always the light one unless a test asks for another."
    from moodle_dl.gui.theme import LIGHT, install_theme

    installed_theme = install_theme(qapp)
    if installed_theme.colors is not LIGHT:
        installed_theme.use(LIGHT)
    return installed_theme


@pytest.fixture(autouse=True)
def no_thread_outlives_its_test(isolated_qt_settings):
    from moodle_dl.gui.workers import AsyncWorker

    yield
    assert AsyncWorker.wait_for_running(WAIT_MS / 1000)


@pytest.fixture
def window(qtbot, workdir):
    from moodle_dl.gui.main_window import MainWindow

    def open_window():
        main_window = MainWindow(make_opts(workdir))
        qtbot.addWidget(main_window)
        main_window.show()
        return main_window

    return open_window


@pytest.fixture
def german(qapp, isolated_qt_settings):
    from PySide6.QtCore import QLocale

    from moodle_dl.gui import i18n

    locale_before = QLocale()
    i18n.install_translators(qapp, 'de')
    yield
    for translator in i18n._translators:
        qapp.removeTranslator(translator)
    i18n._translators.clear()
    QLocale.setDefault(locale_before)


@pytest.fixture
def messages_are_followed_long(monkeypatch):
    "A page brings a message into sight only for a second, which can be too short on a busy computer."
    monkeypatch.setattr('moodle_dl.gui.widgets.page_scroll._FOLLOW_MILLISECONDS', WAIT_MS)


@pytest.fixture
def large_font(qapp, theme):
    font_before = qapp.font()
    font = qapp.font()
    font.setPointSizeF(font.pointSizeF() * 2)
    qapp.setFont(font)
    theme.apply()
    yield
    qapp.setFont(font_before)
    theme.apply()


@pytest.fixture
def window_with_courses(qtbot, fake_moodle, workdir):
    "The main window after a scan that found one file in each of two courses."
    from moodle_dl.gui.main_window import MainWindow
    from tests.gui.helpers import add_course

    add_course(fake_moodle)
    url = fake_moodle.add_file('10/mod_resource/content/1/sheet.pdf', b'%PDF-1.4 sheet\n')
    sheet = resource_module(702, 'Sheet', url, 'sheet.pdf', 15, 1)
    fake_moodle.add_course(304, 'Algebra', [section(32, 'Week 1', [sheet])])
    write_config(workdir, fake_moodle, download_forums=True)
    main_window = MainWindow(make_opts(workdir))
    qtbot.addWidget(main_window)
    main_window.resize(800, 600)
    main_window.show()
    page = main_window.download_page
    # The files are shown a moment before the scan has ended, and a new scan waits for that.
    qtbot.waitUntil(lambda: page.start_btn.isEnabled() and not page._workers.is_running, timeout=WAIT_MS)
    return main_window
