import pytest

from tests.contract.ways import CommandLine, Core, Gui
from tests.gui.isolation import forbid_other_programs, nothing_outlives_the_test, own_qt_settings


@pytest.fixture
def isolated_gui(tmp_path, monkeypatch, qapp):
    forbid_other_programs(monkeypatch)
    with own_qt_settings(tmp_path, monkeypatch), nothing_outlives_the_test():
        yield


@pytest.fixture(params=['core', 'command line', pytest.param('gui', marks=pytest.mark.gui)])
def way(request, workdir, caplog, capsys, monkeypatch):
    "Each check that uses it runs once for each way."
    if request.param == 'command line':
        return CommandLine(workdir)
    if request.param == 'core':
        return Core(workdir, caplog, capsys, monkeypatch)
    request.getfixturevalue('isolated_gui')
    return Gui(workdir, caplog, capsys, monkeypatch, request.getfixturevalue('qtbot'))


@pytest.fixture(params=['core', pytest.param('gui', marks=pytest.mark.gui)])
def way_to_skip(request, workdir, caplog, capsys, monkeypatch):
    if request.param == 'core':
        return Core(workdir, caplog, capsys, monkeypatch)
    request.getfixturevalue('isolated_gui')
    return Gui(workdir, caplog, capsys, monkeypatch, request.getfixturevalue('qtbot'))
