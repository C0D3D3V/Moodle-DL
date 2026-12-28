"""What every test with widgets needs, whatever folder it is in. Imports Qt only when it runs."""

import contextlib
import gc
from collections.abc import Iterator
from pathlib import Path

from tests.gui.helpers import WAIT_MS


@contextlib.contextmanager
def own_qt_settings(folder: Path, monkeypatch) -> Iterator[None]:
    "Keep QSettings (for example the window geometry) out of the real profile and out of other tests that run now."
    from PySide6.QtCore import QSettings, QStandardPaths

    def settings_of_this_test(*_):
        return QSettings(str(folder / 'qt-settings.ini'), QSettings.Format.IniFormat)

    monkeypatch.setattr('moodle_dl.gui.gui_settings.QSettings', settings_of_this_test)
    QStandardPaths.setTestModeEnabled(True)
    yield
    QStandardPaths.setTestModeEnabled(False)


@contextlib.contextmanager
def nothing_outlives_the_test() -> Iterator[None]:
    """
    Neither a thread nor a widget. pytest-qt only asks Qt to delete the widgets later. That would happen in a later
    test, beside its threads, and crash the process if one of them collects garbage at that moment.
    """
    from PySide6.QtCore import QCoreApplication, QEvent

    from moodle_dl.gui.workers import AsyncWorker

    gc.disable()
    try:
        yield
        assert AsyncWorker.wait_for_running(WAIT_MS / 1000)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    finally:
        gc.enable()
