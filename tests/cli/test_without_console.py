"""A Windows program without a console has no sys.stdout and no sys.stderr."""

import sys

import pytest

from tests.conftest import run_cli, write_config
from tests.fake_moodle import resource_module, section

WITHOUT_CONSOLE = 'import sys; sys.stdin = sys.stdout = sys.stderr = None\n'
PDF = b'%PDF-1.4 exercise sheet\n'


@pytest.fixture(autouse=True)
def user_log(tmp_path, monkeypatch):
    "The log for the time before the folder of the user is known, on every system."
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'profile'))
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'profile'))
    monkeypatch.setenv('HOME', str(tmp_path / 'profile'))

    def read() -> str:
        return '\n'.join(path.read_text(encoding='utf-8') for path in (tmp_path / 'profile').rglob('MoodleDL.log'))

    return read


def test_sync_works_and_logs_to_its_file(fake_moodle, workdir, user_log):
    url = fake_moodle.add_file('77/mod_resource/content/3/sheet01.pdf', PDF)
    module = resource_module(601, 'Sheet 01', url, 'sheet01.pdf', len(PDF), 1_700_000_100)
    fake_moodle.add_course(202, 'Analysis I', [section(21, 'Exercises', [module])])
    write_config(workdir, fake_moodle)

    result = run_cli('--path', str(workdir), prepare=WITHOUT_CONSOLE)

    assert result.returncode == 0
    assert (workdir / 'Analysis I' / 'Exercises' / 'sheet01.pdf').read_bytes() == PDF
    assert 'All done' in (workdir / 'MoodleDL.log').read_text(encoding='utf-8')
    assert user_log() == ''


def test_missing_config_is_logged(workdir):
    result = run_cli('--path', str(workdir), prepare=WITHOUT_CONSOLE)

    assert result.returncode != 0
    assert '--init' in (workdir / 'MoodleDL.log').read_text(encoding='utf-8')


def test_wrong_folder_is_logged_for_the_user(tmp_path, user_log):
    result = run_cli('--path', str(tmp_path / 'gone'), prepare=WITHOUT_CONSOLE)

    assert result.returncode == 2
    assert 'is not a valid path' in user_log()


def test_log_goes_to_the_user_if_the_folder_can_not_be_written(workdir, user_log):
    # A folder with this name can not be opened as a file on any system, also not by root.
    (workdir / 'MoodleDL.log').mkdir()

    run_cli('--path', str(workdir), prepare=WITHOUT_CONSOLE)

    assert '--init' in user_log()
    if sys.platform != 'win32':
        [folder] = {path.parent for path in (workdir.parent / 'profile').rglob('MoodleDL.log')}
        assert folder.stat().st_mode & 0o077 == 0


def test_crash_at_the_start_is_logged(workdir):
    crash = "import moodle_dl.main\ndef crash(*_): raise RuntimeError('broken installation')\n"
    crash += 'moodle_dl.main.log_environment = crash\n'

    result = run_cli('--path', str(workdir), prepare=crash + WITHOUT_CONSOLE)

    assert result.returncode == 1
    log = (workdir / 'MoodleDL.log').read_text(encoding='utf-8')
    assert 'RuntimeError: broken installation' in log
    assert 'Traceback' in log


def test_with_a_console_no_log_file_is_written(workdir, user_log):
    result = run_cli('--path', str(workdir))

    assert '--init' in result.stderr
    assert list(workdir.iterdir()) == []
    assert user_log() == ''
