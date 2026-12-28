"""What cron and scripts see of the lock: a second run ends at once, and a killed one blocks nobody."""

import subprocess
import sys

import pytest

from tests.conftest import run_cli, write_config
from tests.fake_moodle import add_course_with_two_files
from tests.waiting import LIMIT_SECONDS

PDF = b'%PDF-1.4 notes\n'
STANDS_STILL = """
import sys
from moodle_dl import main
def stand_still(*_):
    print('working', flush=True)
    sys.stdin.read()
main.choose_task = stand_still
main.main()
"""


@pytest.fixture
def folder(workdir, fake_moodle):
    add_course_with_two_files(fake_moodle, PDF)
    write_config(workdir, fake_moodle)
    return workdir


@pytest.fixture
def other_run(folder):
    with subprocess.Popen(
        [sys.executable, '-c', STANDS_STILL, '--path', str(folder)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    ) as process:
        assert process.stdout.readline() == 'working\n'
        yield process
        process.kill()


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
    assert other_run.poll() is None


@pytest.mark.parametrize('end', ['ends', 'is killed'])
def test_after_a_run_the_next_one_works(folder, other_run, end):
    if end == 'ends':
        other_run.stdin.close()
    else:
        other_run.kill()
    other_run.wait(LIMIT_SECONDS)
    assert (folder / 'running.lock').exists() is (end == 'is killed')

    result = run_cli('--path', str(folder))

    assert result.returncode == 0, result.stdout + result.stderr
    assert files(folder) == ['done.pdf', 'stalled.pdf']
    assert not (folder / 'running.lock').exists()


def test_a_run_with_an_error_leaves_no_lock(folder, fake_moodle):
    fake_moodle.ws['core_webservice_get_site_info'] = {'exception': 'x', 'errorcode': 'x', 'message': 'x'}

    assert run_cli('--path', str(folder)).returncode == 1

    assert not (folder / 'running.lock').exists()
