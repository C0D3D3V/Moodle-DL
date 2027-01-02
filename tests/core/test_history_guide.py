"""The script for git in docs/user/history.md, as a student would copy it."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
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


def entry_of_the_guide(script):
    "On Windows that of the guide, if Git for Windows is in its usual folder"
    (program, path) = re.search(r'^ *`"(.*sh\.exe.*) (.*save-history.*)"`$', GUIDE.read_text('utf-8'), re.M).groups()
    program = json.loads(f'"{program}"')
    if sys.platform == 'win32' and Path(program.strip('"')).exists():
        return f'{program} "{script}"'
    return f'sh "{script.as_posix()}"'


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

    def run(*arguments, folder='moodle-history'):
        result = subprocess.run(
            ['git', *arguments], cwd=workdir / folder, capture_output=True, encoding='utf-8', check=False
        )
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
    misc_folder = workdir / 'data of moodle-dl'
    misc_folder.mkdir()
    (misc_folder / 'Cookies.txt').write_text(COOKIE)
    config, opts = load_configured(
        workdir,
        fake_moodle,
        post_sync_command=entry_of_the_guide(script),
        misc_files_path=str(misc_folder),
    )
    return Session(opts, config)


def save_history(workdir):
    return subprocess.run(
        ['sh', 'save-history.sh'], cwd=workdir, check=False, capture_output=True, encoding='utf-8'
    ).returncode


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
    (course / 'TALK 2.MP4').write_text('x')
    for name in ('big [1].zip', 'big 1.zip'):
        with open(course / name, 'wb') as file:
            file.truncate(51_300_000 if '[' in name else 10)

    save_history(workdir)

    assert names_in_the_history(git) == {'Algebra/notes.pdf', 'Algebra/big 1.zip'}


def test_script_of_the_guide_leaves_the_repository_of_the_user_alone(workdir, session_with_history, git):
    course, notes = workdir / 'Algebra', workdir / 'my-private-notes'
    for folder in (course, notes):
        folder.mkdir()
        (folder / 'a.txt').write_text('x')
    git('init', folder='.')
    (workdir / '.git' / 'info' / 'exclude').write_text('my-private-notes/')
    (workdir / '.gitignore').write_text('!config.json*\n!Cookies.txt\n')
    git('add', 'Algebra', folder='.')
    before = {path: path.read_bytes() for path in (workdir / '.git').rglob('*') if path.is_file()}

    assert save_history(workdir) == 0

    assert {path: path.read_bytes() for path in (workdir / '.git').rglob('*') if path.is_file()} == before
    assert names_in_the_history(git) == {'Algebra/a.txt'}


def test_script_of_the_guide_leaves_a_repository_above_alone(workdir, tmp_path, session_with_history, git):
    (workdir / 'Algebra').mkdir()
    (workdir / 'Algebra' / 'a.txt').write_text('x')
    git('init', str(tmp_path), folder='.')
    exclude = tmp_path / '.git' / 'info' / 'exclude'
    exclude.write_text('*')

    assert save_history(workdir) == 0

    assert exclude.read_text() == '*'
    assert not (tmp_path / '.git' / 'index').exists()
    assert names_in_the_history(git) == {'Algebra/a.txt'}


def test_script_of_the_guide_saves_the_other_files_if_some_can_not_be_saved(workdir, session_with_history, git):
    for name in ('Algebra', 'Exercise'):
        (workdir / name).mkdir()
        (workdir / name / 'a.txt').write_text('x')
    git('init', 'Exercise', folder='.')
    locked = workdir / 'Algebra' / 'locked.txt'
    locked.write_text('x')
    locked.chmod(0)
    is_locked = not os.access(locked, os.R_OK)

    result = save_history(workdir)
    locked.chmod(0o600)

    assert (result != 0) == is_locked
    assert names_in_the_history(git) >= {'Algebra/a.txt'}
    assert 'Exercise/a.txt' not in names_in_the_history(git)


def test_commands_of_the_guide_give_an_old_version_back_although_commits_are_signed(
    workdir, session_with_history, git, tmp_path
):
    (tmp_path / 'no settings').write_text('[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = no-such-program\n')
    course, moved = workdir / 'Algebra', workdir / 'Week 2'
    for folder in (course, moved):
        folder.mkdir()
    for content in (b'first\r\n', b'second\r\n'):
        (course / 'slides.pdf').write_bytes(content)
        assert save_history(workdir) == 0
    (course / 'slides.pdf').rename(moved / 'slides.pdf')
    assert save_history(workdir) == 0

    _, log, checkout = (shlex.split(line) for line in block_of_the_guide('cd moodle-history').splitlines())
    commits = git(*log[1:-2], '--format=%H', '--', 'Week 2/slides.pdf')
    first = commits.split()[-1]
    git(*(first if word == 'COMMIT' else word for word in checkout[1:]))

    assert (workdir / 'moodle-history' / 'Algebra' / 'slides.pdf').read_bytes() == b'first\r\n'
    assert save_history(workdir) == 0
    assert (moved / 'slides.pdf').read_bytes() == b'second\r\n'
