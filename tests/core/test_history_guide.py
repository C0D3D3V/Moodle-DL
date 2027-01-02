"""The script for git in docs/user/history.md, as a student would copy it."""

import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import sync
from tests.conftest import load_configured
from tests.core.test_moved_files import resource, set_course
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN

GUIDE = Path(__file__).parents[2] / 'docs' / 'user' / 'history.md'
COOKIE = 'cookie-of-the-student'

pytestmark = pytest.mark.skipif(not (shutil.which('git') and shutil.which('sh')), reason='needs git and sh')


def block_of_the_guide(first_line):
    (block,) = [
        block
        for block in re.findall(r'^ *```sh\n(.*?)^ *```', GUIDE.read_text(encoding='utf-8'), re.DOTALL | re.MULTILINE)
        if textwrap.dedent(block).startswith(first_line)
    ]
    return textwrap.dedent(block)


@pytest.fixture
def git(workdir, tmp_path, monkeypatch):
    "Runs git in the download folder, without the settings of the developer."
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(tmp_path / 'no settings'))
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    # An unfinished cleanup of git would still hold files when the folder of the test is deleted.
    for number, (key, value) in enumerate((('gc.auto', '0'), ('core.quotepath', 'false'))):
        monkeypatch.setenv(f'GIT_CONFIG_KEY_{number}', key)
        monkeypatch.setenv(f'GIT_CONFIG_VALUE_{number}', value)
    monkeypatch.setenv('GIT_CONFIG_COUNT', '2')

    def run(*arguments):
        result = subprocess.run(['git', *arguments], cwd=workdir, capture_output=True, encoding='utf-8', check=False)
        assert result.returncode == 0, result.stderr
        return result.stdout

    return run


@pytest.fixture
def session_with_history(workdir, fake_moodle, git):
    script = workdir / 'save-history.sh'
    script.write_text(block_of_the_guide('#!/bin/sh'), encoding='utf-8', newline='\n')
    (workdir / 'Cookies.txt').write_text(COOKIE)
    (workdir / 'moodle_state.db.bak').write_text('copy of the database')
    (workdir / 'config.json.broken').write_text(TOKEN)
    (workdir / 'MoodleDL.log').write_text('log')
    commands = block_of_the_guide('git init').replace('sh save-history.sh', f'sh "{script.as_posix()}"')
    subprocess.run(['sh', '-c', f'set -e\n{commands}'], cwd=workdir, check=True, capture_output=True)
    misc_folder = workdir / 'data of moodle-dl'
    misc_folder.mkdir()
    (misc_folder / 'Cookies.txt').write_text(COOKIE)
    config, opts = load_configured(
        workdir,
        fake_moodle,
        post_sync_command=f'sh "{script.as_posix()}"',
        misc_files_path=str(misc_folder),
    )
    return Session(opts, config)


def names_in_the_history(git):
    return set(filter(None, git('log', '--all', '--name-only', '--format=').splitlines()))


def test_script_of_the_guide_keeps_all_versions_and_no_secret(workdir, fake_moodle, session_with_history, git, caplog):
    name = 'ü [1] -rf *.pdf'
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 501, b'first version', name)])
    sync(session_with_history, RunControl(), [])
    sync(session_with_history, RunControl(), [])
    changed = resource(fake_moodle, 501, b'second version', name, timemodified=1_700_000_999)
    set_course(fake_moodle, Week_1=[changed])

    sync(session_with_history, RunControl(), [])

    (path,) = [path for path in names_in_the_history(git) if '_old' not in path]
    commits = git('log', '--format=%H', '--', f':(literal){path}').split()
    assert [git('show', f'{commit}:{path}') for commit in commits] == ['second version', 'first version']
    assert names_in_the_history(git) == {path, path.replace('.pdf', '_old.pdf')}
    everything = git('log', '--all', '-p', '--text')
    for secret in (TOKEN, PRIVATE_TOKEN, COOKIE):
        assert secret not in everything
    assert 'did not work' not in caplog.text


def test_script_of_the_guide_leaves_out_videos_big_files_and_files_of_moodle_dl(workdir, session_with_history, git):
    course = workdir / 'Algebra'
    course.mkdir()
    for name in ('notes.pdf', 'talk.mp4', 'config.json', 'half.pdf.part'):
        (course / name).write_text('x')
    for name in ('big [1].zip', 'big 1.zip'):
        with open(course / name, 'wb') as file:
            file.truncate(51_300_000 if '[' in name else 10)

    subprocess.run(['sh', str(workdir / 'save-history.sh')], cwd=workdir, check=True)

    assert names_in_the_history(git) == {'Algebra/notes.pdf', 'Algebra/big 1.zip'}
