"""What a run without a window says after a damaged config.json was replaced, and after a logout."""

import json

import pytest

from moodle_dl.switched_off import KEY_OF_THE_NOTE
from tests.config_on_disk import edit, saved_in
from tests.conftest import run_cli, write_config

NOTE = {
    'options': ['download_submissions'],
    'courses': {'download_open_quiz_attempts': [303]},
    'servers': ['files.example'],
    'copy': 'config.json.broken',
}


@pytest.fixture
def path(workdir, fake_moodle):
    write_config(workdir, fake_moodle, **{KEY_OF_THE_NOTE: NOTE})
    (workdir / 'config.json.broken').write_text('{', encoding='utf-8')
    return workdir / 'config.json'


def test_only_the_first_run_says_what_is_off(workdir, path):
    first = run_cli('--path', str(workdir), '--log-to-file')
    second = run_cli('--path', str(workdir))

    output = first.stdout + first.stderr
    log = (workdir / 'MoodleDL.log').read_text(encoding='utf-8')
    for text in (output, log):
        assert 'download_submissions' in text
        assert 'download_open_quiz_attempts of the course 303' in text
        assert 'files.example' in text
        assert 'config.json.broken' in text
    assert first.returncode == second.returncode == 0
    assert 'download_submissions' not in second.stdout + second.stderr
    assert saved_in(path)[KEY_OF_THE_NOTE]['options'] == ['download_submissions']


def test_the_command_after_a_download_has_a_sentence_of_its_own(workdir, path):
    edit(path, **{KEY_OF_THE_NOTE: {'options': ['post_sync_command']}})

    result = run_cli('--path', str(workdir))

    output = result.stdout + result.stderr
    assert 'The command after a download (post_sync_command) does not run any more' in output
    assert 'These settings were on' not in output


def test_a_quiet_run_keeps_it_for_the_next_one(workdir, path):
    quiet = run_cli('--path', str(workdir), '--quiet')
    loud = run_cli('--path', str(workdir))

    assert 'download_submissions' not in quiet.stdout + quiet.stderr
    assert 'download_submissions' in loud.stdout + loud.stderr


def test_a_run_after_a_logout_says_how_to_log_in_and_asks_nobody(workdir, path):
    edit(path, token=None)
    before = json.loads(path.read_text(encoding='utf-8'))

    result = run_cli('--path', str(workdir))

    assert result.returncode == 1
    assert 'Nobody is logged in. Log in with `moodle-dl --new-token`.' in result.stdout + result.stderr
    assert saved_in(path).keys() == before.keys()
