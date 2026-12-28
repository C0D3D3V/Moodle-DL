"""A login saves the same in every way, all at once, and shows no secret."""

import json

import pytest

from tests.conftest import run_cli, write_config
from tests.contract.ways import WRITES_THE_CONFIG, sso_answer
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN

OLD_LOGIN = {'token': 'tokenoftheoldlogin0123', 'privatetoken': 'privateoftheoldlogin0123'}
PASSWORD = 'correct horse'


@pytest.fixture
def config_path(workdir, fake_moodle):
    return write_config(workdir, fake_moodle, **OLD_LOGIN, some_future_key=1)


def saved(config_path) -> dict:
    return json.loads(config_path.read_text(encoding='utf-8'))


LOGINS = {
    'password': (lambda way: way.log_in_with_password('student', PASSWORD), PRIVATE_TOKEN),
    'sso answer': (lambda way: way.log_in_with_sso_answer(sso_answer(TOKEN, PRIVATE_TOKEN)), PRIVATE_TOKEN),
    'token': (lambda way: way.log_in_with_token(TOKEN), OLD_LOGIN['privatetoken']),
}


@pytest.mark.parametrize(('log_in', 'private_token'), LOGINS.values(), ids=LOGINS)
def test_a_login_is_saved_in_one_write_and_shows_no_secret(way, config_path, fake_moodle, log_in, private_token):
    before = saved(config_path)

    shown = log_in(way)

    assert saved(config_path) == {**before, 'token': TOKEN, 'privatetoken': private_token}
    assert shown.count(WRITES_THE_CONFIG) == 1
    secrets = (TOKEN, PRIVATE_TOKEN, PASSWORD, sso_answer(TOKEN, PRIVATE_TOKEN).partition('=')[2], *OLD_LOGIN.values())
    assert [secret for secret in secrets if secret in shown] == []
    assert set(fake_moodle.requests) <= {'POST /login/token.php'}


FAILED_LOGINS = {
    'wrong password': lambda way: way.log_in_with_password('student', 'geheim-7-wrong'),
    'no answer of a login': lambda way: way.log_in_with_sso_answer('https://moodle.invalid/?token=TmV2ZXI='),
    'answer without a token': lambda way: way.log_in_with_sso_answer(sso_answer('', '')),
}


@pytest.mark.parametrize('log_in', FAILED_LOGINS.values(), ids=FAILED_LOGINS)
def test_a_failed_login_keeps_the_old_one_and_shows_no_secret(way, config_path, log_in):
    before = config_path.read_bytes()

    shown = log_in(way)

    assert config_path.read_bytes() == before
    assert WRITES_THE_CONFIG not in shown
    assert 'TypeError' not in shown
    assert 'geheim-7-wrong' not in shown
    assert 'TmV2ZXI=' not in shown


def test_a_login_that_is_killed_while_it_is_saved_leaves_the_old_one(config_path, workdir):
    before = config_path.read_bytes()
    killed = 'import os\nos.replace = lambda *_: os._exit(9)\n'

    result = run_cli('--path', str(workdir), '--new-token', '--token', TOKEN, prepare=killed)

    assert result.returncode == 9
    assert config_path.read_bytes() == before


def test_the_command_line_names_an_unusable_answer_of_the_browser(config_path, workdir):
    answer = 'import builtins\nbuiltins.input = lambda *_: "https://moodle.invalid/"\n'

    result = run_cli('--path', str(workdir), '--new-token', '--sso', prepare=answer)

    assert result.returncode == 1
    assert 'Exception: Invalid URL!' in result.stderr + result.stdout
