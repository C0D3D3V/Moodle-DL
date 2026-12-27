"""Fixtures of the GUI tests. They import Qt when they run, because this file is also read without PySide6."""

import pytest

from tests.conftest import make_opts
from tests.gui.helpers import WAIT_MS


@pytest.fixture(autouse=True)
def isolated_qt_settings(tmp_path, monkeypatch):
    "Keep QSettings (window geometry, language) out of the real profile and out of other tests that run now."
    from PySide6.QtCore import QSettings, QStandardPaths

    def settings_of_this_test(*_):
        return QSettings(str(tmp_path / 'qt-settings.ini'), QSettings.Format.IniFormat)

    monkeypatch.setattr('moodle_dl.gui.gui_settings.QSettings', settings_of_this_test)
    QStandardPaths.setTestModeEnabled(True)
    yield
    QStandardPaths.setTestModeEnabled(False)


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
