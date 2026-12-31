"""Fixtures of the GUI tests. They import Qt when they run, because this file is also read without PySide6."""

import logging
import os
import sys
import threading
import warnings

import pytest
from werkzeug import Response

from tests.conftest import make_opts, write_config
from tests.fake_moodle import FakeMoodle, resource_module, section
from tests.gui.helpers import WAIT_MS
from tests.gui.isolation import forbid_other_programs, nothing_outlives_the_test, own_qt_settings, remove_translators

if sys.platform == 'win32':
    # The offscreen platform finds no fonts on Windows by itself and draws boxes in place of letters.
    os.environ.setdefault('QT_QPA_FONTDIR', os.path.join(os.environ['WINDIR'], 'Fonts'))


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown():
    "pytest-qt closes the windows before the end of the fixtures. Nobody answers a question about unsaved changes then."
    if 'moodle_dl.gui.main_window' in sys.modules:
        from PySide6.QtWidgets import QApplication

        from moodle_dl.gui.main_window import MainWindow

        for window in QApplication.topLevelWidgets():
            if isinstance(window, MainWindow):
                window._closes_without_question = True
    return (yield)


@pytest.fixture(autouse=True)
def isolated_qt_settings(tmp_path, monkeypatch):
    with own_qt_settings(tmp_path, monkeypatch):
        yield


@pytest.fixture(autouse=True)
def nothing_starts_outside(monkeypatch):
    forbid_other_programs(monkeypatch)


@pytest.fixture(autouse=True)
def theme(qapp):
    "The look that the user sees, always the light one unless a test asks for another."
    from moodle_dl.gui.theme import LIGHT, install_theme

    installed_theme = install_theme(qapp)
    if installed_theme.colors is not LIGHT:
        installed_theme.use(LIGHT)
    return installed_theme


@pytest.fixture(autouse=True)
def nothing_outlives_its_test(isolated_qt_settings):
    with nothing_outlives_the_test():
        yield


@pytest.fixture
def set_double_click_interval(qapp):
    "In milliseconds. The buttons that stop a scan ignore the second click of a double click that has started it."
    interval_before = qapp.doubleClickInterval()
    yield qapp.setDoubleClickInterval
    qapp.setDoubleClickInterval(interval_before)


@pytest.fixture
def let_every_press_count(set_double_click_interval, qtbot):
    def let(page) -> None:
        set_double_click_interval(0)
        qtbot.waitUntil(lambda: not page._is_second_click(), timeout=WAIT_MS)

    return let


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
def login_page(qtbot, workdir, monkeypatch, caplog):
    "Without a login before, in a small window, and with a browser that shows nothing."
    from moodle_dl.config import ConfigHelper
    from moodle_dl.gui.pages import login_in_built_in_browser
    from moodle_dl.gui.pages.login_page import LoginPage
    from tests.gui.fake_browser import FakeWebLoginView

    # caplog shows the lines before the registered secrets are replaced.
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(login_in_built_in_browser, 'WebLoginView', FakeWebLoginView)
    opts = make_opts(workdir)
    page = LoginPage(ConfigHelper(opts), opts)
    qtbot.addWidget(page)
    page.resize(800, 600)
    page.show()
    with qtbot.waitActive(page, timeout=WAIT_MS):
        page.activateWindow()
    return page


@pytest.fixture
def root_log_level():
    "Returns a function that reads the level, and restores what saving the settings changes."
    loggers = [logging.getLogger(name) for name in (None, 'requests', 'urllib3', 'asyncio')]
    levels = [logger.level for logger in loggers]
    with warnings.catch_warnings():
        yield lambda: loggers[0].level
    for logger, level in zip(loggers, levels, strict=True):
        logger.setLevel(level)


@pytest.fixture
def language_of_the_test(qapp, isolated_qt_settings):
    "The test can load another one."
    from PySide6.QtCore import QLocale

    locale_before = QLocale()
    yield
    remove_translators(qapp)
    QLocale.setDefault(locale_before)


@pytest.fixture
def german(qapp, language_of_the_test):
    from moodle_dl.gui import i18n

    i18n.install_translators(qapp, 'de')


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


@pytest.fixture
def stalled_files(fake_moodle, monkeypatch):
    "Names of files that Moodle starts to send, but does not finish before the test ends."
    names = set()
    may_end = threading.Event()
    send_file = FakeMoodle._handle_file

    def send(site, request):
        if request.path.rpartition('/')[2] not in names:
            return send_file(site, request)

        def chunks():
            yield b'x' * 70_000
            may_end.wait(WAIT_MS / 1000)

        return Response(chunks(), content_type='application/pdf', headers={'Content-Length': str(10**9)})

    monkeypatch.setattr(FakeMoodle, '_handle_file', send)
    yield names
    may_end.set()
