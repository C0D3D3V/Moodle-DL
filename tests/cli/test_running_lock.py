"""What cron and scripts see of the lock: a second run ends at once, and a killed one blocks nobody."""

import pytest

from tests.conftest import run_cli, write_config
from tests.fake_moodle import add_course_with_two_files
from tests.other_program import OtherProgram

PDF = b'%PDF-1.4 notes\n'
STANDS_STILL = """
from moodle_dl import main
def stand_still(*_):
    say_ready()
    wait_for_the_end()
main.choose_task = stand_still
main.main()
"""


@pytest.fixture
def folder(workdir, fake_moodle):
    add_course_with_two_files(fake_moodle, PDF)
    write_config(workdir, fake_moodle)
    return workdir


@pytest.fixture
def other_run(folder, tmp_path):
    program = OtherProgram(tmp_path / 'other run', STANDS_STILL, '--path', str(folder))
    yield program
    program.clean_up()


def files(folder):
    return sorted(path.name for path in folder.rglob('*.pdf'))


@pytest.mark.parametrize('flags', [[], ['--manage-database'], ['--config']], ids=str)
def test_a_second_run_ends_at_once_and_changes_nothing(folder, other_run, fake_moodle, flags):
    result = run_cli('--path', str(folder), *flags)

    assert result.returncode == 1
    path = folder / 'running.lock'
    message = f'Exception: A downloader is already running. Delete {path} if you think this is wrong.'
    assert message in result.stdout + result.stderr
    assert fake_moodle.requests == []
    assert path.exists()
    assert other_run.is_running


@pytest.mark.parametrize('end', ['ends', 'is killed'])
def test_after_a_run_the_next_one_works(folder, other_run, end):
    if end == 'ends':
        other_run.let_it_end()
    else:
        other_run.kill()
    assert (folder / 'running.lock').exists() is (end == 'is killed')

    result = run_cli('--path', str(folder))

    assert result.returncode == 0, result.stdout + result.stderr
    assert files(folder) == ['done.pdf', 'stalled.pdf']
    assert not (folder / 'running.lock').exists()


def test_a_run_with_an_error_leaves_no_lock(folder, fake_moodle):
    fake_moodle.ws['core_webservice_get_site_info'] = {'exception': 'x', 'errorcode': 'x', 'message': 'x'}

    assert run_cli('--path', str(folder)).returncode == 1

    assert not (folder / 'running.lock').exists()
