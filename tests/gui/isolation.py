"""What every test with widgets needs, whatever folder it is in. Imports Qt only when it runs."""

import contextlib
from collections.abc import Iterator
from pathlib import Path

from tests.gui.helpers import WAIT_MS


@contextlib.contextmanager
def own_qt_settings(folder: Path, monkeypatch) -> Iterator[None]:
    """
    Keep QSettings (for example the window geometry and the last folder), the locks of the windows and the proposed
    folder out of the real profile and out of other tests that run now.
    """
    from PySide6.QtCore import QSettings, QStandardPaths

    def settings_of_this_test(*_):
        return QSettings(str(folder / 'qt-settings.ini'), QSettings.Format.IniFormat)

    monkeypatch.setattr('moodle_dl.gui.gui_settings.QSettings', settings_of_this_test)
    monkeypatch.setattr('moodle_dl.gui.one_window.folder_of_the_locks', lambda: folder / 'locks')
    monkeypatch.setattr('moodle_dl.gui.pages.folder_page._home', lambda: folder / 'home')
    QStandardPaths.setTestModeEnabled(True)
    yield
    QStandardPaths.setTestModeEnabled(False)


def with_an_own_profile(profile: Path) -> str:
    """
    The same for a test that starts the program with a window: Python code that runs before it. Environment variables
    are not enough, because on Windows and macOS the settings do not follow them.
    """
    return f"""
from pathlib import Path
from PySide6.QtCore import QSettings, QStandardPaths
from moodle_dl.gui import gui_settings, one_window
from moodle_dl.gui.pages import folder_page
profile = Path({str(profile)!r})
gui_settings.QSettings = lambda *_: QSettings(str(profile / 'qt-settings.ini'), QSettings.Format.IniFormat)
one_window.folder_of_the_locks = lambda: profile / 'locks'
folder_page._home = lambda: profile
QStandardPaths.setTestModeEnabled(True)
"""


def forbid_other_programs(monkeypatch) -> None:
    "Neither the browser of the system nor the second process that tries the built-in one."
    from moodle_dl.gui import open_link, workers

    def open_url(url):
        raise AssertionError(f'A test would have opened {url.toString()}')

    async def works():
        return None

    monkeypatch.setattr(open_link.QDesktopServices, 'openUrl', open_url)
    monkeypatch.setattr(workers, 'find_browser_fault', works)


@contextlib.contextmanager
def nothing_outlives_the_test() -> Iterator[None]:
    """
    Neither a thread nor a widget. pytest-qt only asks Qt to delete the widgets later. That would happen in a later
    test, beside its threads, and crash the process if one of them collects garbage at that moment.
    """
    from PySide6.QtCore import QCoreApplication, QEvent

    from moodle_dl.gui.workers import AsyncWorker

    yield
    assert AsyncWorker.wait_for_running(WAIT_MS / 1000)
    # Not let_qt_finish(): it would first deliver the last result, and a page can start its next worker then.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
