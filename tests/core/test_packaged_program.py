import os
import shutil
import subprocess
import sys

import pytest
from yt_dlp.utils import Popen

from moodle_dl.packaged_program import (
    environment_for_other_programs,
    ignore_programs_in_current_folder,
    path_of_program,
)
from tests.core.test_external_program import run_program

IGNORE_CURRENT_FOLDER = 'NODEFAULTCURRENTDIRECTORYINEXEPATH'
PRINT_LIBRARY_PATH = 'import os; print("libraries:", os.environ.get("LD_LIBRARY_PATH"))'


@pytest.fixture
def package(tmp_path, monkeypatch):
    "As if the program ran from a mounted AppImage."
    app_dir = tmp_path / 'mount'
    package = app_dir / 'usr' / '_internal'
    package.mkdir(parents=True)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(package), raising=False)
    monkeypatch.setenv('APPDIR', str(app_dir))
    monkeypatch.setenv('APPIMAGE', '/home/student/Moodle-DL.AppImage')
    monkeypatch.setenv('LD_LIBRARY_PATH', str(package))
    monkeypatch.delenv('LD_LIBRARY_PATH_ORIG', raising=False)
    return package


def test_outside_of_a_package_nothing_changes(monkeypatch):
    monkeypatch.setenv('APPIMAGE', '/home/student/Terminal.AppImage')

    assert environment_for_other_programs() == dict(os.environ)
    assert path_of_program() == os.path.abspath(sys.argv[0])


def test_other_programs_get_nothing_of_the_package(package, monkeypatch):
    monkeypatch.setenv('PATH', os.pathsep.join([str(package), '/usr/bin', str(package / 'tools')]))
    monkeypatch.setenv('XDG_DATA_DIRS', str(package.parent / 'share'))
    monkeypatch.setenv('QT_PLUGIN_PATH', '/anywhere')
    monkeypatch.setenv('SOME_ADDRESS', 'https://example.org:443/a')

    environment = environment_for_other_programs()

    assert environment['PATH'] == '/usr/bin'
    assert environment['PYINSTALLER_RESET_ENVIRONMENT'] == '1'
    assert environment['SOME_ADDRESS'] == 'https://example.org:443/a'
    assert environment.keys().isdisjoint({'LD_LIBRARY_PATH', 'XDG_DATA_DIRS', 'QT_PLUGIN_PATH', 'APPDIR', 'APPIMAGE'})
    assert not [value for value in environment.values() if str(package) in value]


def test_library_path_of_the_user_comes_back(package, monkeypatch):
    monkeypatch.setenv('LD_LIBRARY_PATH_ORIG', '/opt/cuda/lib')

    environment = environment_for_other_programs()

    assert environment['LD_LIBRARY_PATH'] == '/opt/cuda/lib'
    assert 'LD_LIBRARY_PATH_ORIG' not in environment


def test_external_program_runs_without_the_libraries_of_the_package(package, tmp_path, caplog):
    caplog.set_level('DEBUG')
    script = tmp_path / 'print_library_path.py'
    script.write_text(PRINT_LIBRARY_PATH, encoding='utf-8')

    run_program(f'"{sys.executable}" "{script}" %U', tmp_path)

    assert 'libraries: None' in caplog.text


def test_yt_dlp_starts_programs_without_the_libraries_of_the_package(package):
    output, _, _ = Popen.run([sys.executable, '-c', PRINT_LIBRARY_PATH], text=True, stdout=subprocess.PIPE)

    assert output.strip() == 'libraries: None'


def test_program_of_an_appimage_is_the_file_that_the_user_has(package):
    assert path_of_program() == '/home/student/Moodle-DL.AppImage'


def test_variables_of_another_appimage_do_not_count(package, monkeypatch, tmp_path):
    monkeypatch.setenv('APPDIR', str(tmp_path / 'terminal'))
    monkeypatch.setenv('APPIMAGE', '/home/student/Terminal.AppImage')

    assert path_of_program() == sys.executable
    assert environment_for_other_programs()['APPIMAGE'] == '/home/student/Terminal.AppImage'


@pytest.mark.skipif(sys.platform != 'win32', reason='Only Windows starts programs of the current folder')
def test_windows_starts_nothing_from_the_current_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    shutil.copy(os.path.join(os.environ['SystemRoot'], 'System32', 'whoami.exe'), 'phantomjs.exe')
    monkeypatch.delenv(IGNORE_CURRENT_FOLDER, raising=False)

    assert subprocess.run(['phantomjs'], capture_output=True, check=False).returncode == 0
    monkeypatch.setenv(IGNORE_CURRENT_FOLDER, 'replaced by the next line, and taken back after the test')
    del os.environ[IGNORE_CURRENT_FOLDER]
    ignore_programs_in_current_folder()
    with pytest.raises(FileNotFoundError):
        subprocess.run(['phantomjs'], capture_output=True, check=False)


@pytest.mark.parametrize('of_user', [None, '1'])
def test_other_programs_may_start_programs_of_their_folder(monkeypatch, of_user):
    monkeypatch.setattr(sys, 'platform', 'win32')
    # An own copy, because the variable has to be gone after the test.
    monkeypatch.setattr(os, 'environ', {IGNORE_CURRENT_FOLDER: of_user} if of_user else {})

    ignore_programs_in_current_folder()

    assert os.environ[IGNORE_CURRENT_FOLDER]
    assert environment_for_other_programs() == ({IGNORE_CURRENT_FOLDER: of_user} if of_user else {})
