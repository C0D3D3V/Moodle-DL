import pytest

from tests.contract.ways import CommandLine, Core, Gui


@pytest.fixture
def own_qt_settings(tmp_path, monkeypatch):
    "Keep QSettings out of the real profile, and end no test while one of its threads runs."
    from PySide6.QtCore import QSettings, QStandardPaths

    from moodle_dl.gui.workers import AsyncWorker
    from tests.gui.helpers import WAIT_MS

    def settings_of_this_test(*_):
        return QSettings(str(tmp_path / 'qt-settings.ini'), QSettings.Format.IniFormat)

    monkeypatch.setattr('moodle_dl.gui.gui_settings.QSettings', settings_of_this_test)
    QStandardPaths.setTestModeEnabled(True)
    yield
    QStandardPaths.setTestModeEnabled(False)
    assert AsyncWorker.wait_for_running(WAIT_MS / 1000)


@pytest.fixture(params=['core', 'command line', pytest.param('gui', marks=pytest.mark.gui)])
def way(request, workdir, caplog, capsys, monkeypatch):
    "Each check that uses it runs once for each way."
    if request.param == 'command line':
        return CommandLine(workdir)
    if request.param == 'core':
        return Core(workdir, caplog, capsys, monkeypatch)
    request.getfixturevalue('own_qt_settings')
    return Gui(workdir, caplog, capsys, monkeypatch, request.getfixturevalue('qtbot'))
