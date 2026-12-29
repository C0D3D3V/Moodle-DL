"""A login saves the same in every way, all at once, and shows no secret. A failed one says why."""

import json
from itertools import groupby

import pytest

from tests.conftest import run_cli, write_config
from tests.contract.ways import PASSPORT, WRITES_THE_CONFIG
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN
from tests.fake_web_login import PUBLIC_CONFIG, make_answer

OLD_LOGIN = {'token': 'tokenoftheoldlogin0123', 'privatetoken': 'privateoftheoldlogin0123'}
PASSWORD = 'correct horse'
WRONG_PASSWORD = 'geheim-7-wrong'
REFUSED_TOKEN = 'refusedtoken0123456789abcdef0123'
ASK_FOR_A_TOKEN = 'POST /login/token.php'
ASK_FOR_THE_WAY_TO_LOG_IN = f'GET {PUBLIC_CONFIG}'
ASK_WHOSE_TOKEN_IT_IS = 'POST /webservice/rest/server.php'
ANSWER_WITHOUT_PARTS = 'https://moodle.invalid/?token=TmV2ZXI='


def saved(config_path) -> dict:
    return json.loads(config_path.read_text(encoding='utf-8'))


@pytest.fixture
def config_path(way, workdir, fake_moodle):
    "The old login belongs to another site, if this way asks for the address."
    path = write_config(workdir, fake_moodle, **OLD_LOGIN, some_future_key=1)
    if way.asks_for_the_address:
        old_site = {'moodle_domain': 'old.invalid', 'moodle_path': '/old/', 'use_http': False}
        path.write_text(json.dumps(saved(path) | old_site), encoding='utf-8')
    return path


def answer_of(site: str, passport: str = PASSPORT) -> str:
    return make_answer(site.rstrip('/'), passport, TOKEN, PRIVATE_TOKEN)


def names_of(requests: list[str]) -> list[str]:
    return [request.partition('?')[0] for request in requests]


LOGINS = {
    'password': (lambda way, site: way.log_in_with_password(site, 'student', PASSWORD), PRIVATE_TOKEN),
    'web page': (lambda way, site: way.log_in_on_a_web_page(site, answer_of(site)), PRIVATE_TOKEN),
    'token': (lambda way, site: way.log_in_with_token(site, TOKEN), None),
}


@pytest.mark.parametrize(('log_in', 'private_token'), LOGINS.values(), ids=LOGINS)
def test_a_login_is_saved_in_one_write_and_shows_no_secret(way, config_path, fake_moodle, log_in, private_token):
    before = saved(config_path)

    login = log_in(way, fake_moodle.base_url)

    assert login.is_successful, login.shown
    new_login = {'token': TOKEN, 'userid': 7, 'version': 2024100700}
    if private_token is None:
        del before['privatetoken']
    else:
        new_login['privatetoken'] = private_token
    new_site = {'moodle_domain': fake_moodle.domain, 'moodle_path': '/', 'use_http': True}
    assert saved(config_path) == before | new_login | new_site
    assert login.shown.count(WRITES_THE_CONFIG) == 1
    answer = answer_of(fake_moodle.base_url).partition('=')[2]
    secrets = (TOKEN, PRIVATE_TOKEN, PASSWORD, answer, *OLD_LOGIN.values())
    assert [secret for secret in secrets if secret in login.shown] == []
    asked = names_of(fake_moodle.requests)
    assert asked[0] == ASK_FOR_THE_WAY_TO_LOG_IN
    assert asked[-1] == ASK_WHOSE_TOKEN_IT_IS
    assert set(asked[1:-1]) <= {ASK_FOR_THE_WAY_TO_LOG_IN, ASK_FOR_A_TOKEN}
    assert [call['wsfunction'] for call in fake_moodle.calls] == ['core_webservice_get_site_info']


NOT_COMPLETE = {
    'core': 'WebAnswerError: The answer of the login is not complete.',
    'command line': 'The answer of the login is not complete.',
    'gui': 'The login did not work: The answer of the Moodle is not complete.',
}
NO_ANSWER = NOT_COMPLETE | {
    'core': 'WebAnswerError: This is not the answer of a login.',
    'command line': 'This is not the answer of a login.',
}
OTHER_LOGIN = {
    'core': 'WebAnswerError: The answer belongs to another login.',
    'command line': 'The answer belongs to another login.',
    'gui': 'The login did not work: The answer belongs to another login.',
}
FAILED_LOGINS = {
    'wrong password': (
        lambda way, site: way.log_in_with_password(site, 'student', WRONG_PASSWORD),
        [ASK_FOR_THE_WAY_TO_LOG_IN, ASK_FOR_A_TOKEN],
        {
            'core': 'Error code: invalidlogin',
            'command line': 'Login Failed!',
            'gui': 'Moodle does not know this combination of user name and password.',
        },
    ),
    'shortened answer': (
        lambda way, site: way.log_in_on_a_web_page(site, answer_of(site)[:-4]),
        [ASK_FOR_THE_WAY_TO_LOG_IN],
        NOT_COMPLETE,
    ),
    'answer that somebody else has made': (
        lambda way, site: way.log_in_on_a_web_page(site, answer_of(site, 'another passport')),
        [ASK_FOR_THE_WAY_TO_LOG_IN],
        OTHER_LOGIN,
    ),
    'no answer of a login': (
        lambda way, site: way.log_in_on_a_web_page(site, ANSWER_WITHOUT_PARTS),
        [ASK_FOR_THE_WAY_TO_LOG_IN],
        NO_ANSWER,
    ),
    'token that the Moodle refuses': (
        lambda way, site: way.log_in_with_token(site, REFUSED_TOKEN),
        [ASK_FOR_THE_WAY_TO_LOG_IN, ASK_WHOSE_TOKEN_IT_IS],
        dict.fromkeys(('core', 'command line', 'gui'), 'Moodle does not accept this token.'),
    ),
}


@pytest.mark.parametrize(('log_in', 'requests', 'reasons'), FAILED_LOGINS.values(), ids=FAILED_LOGINS)
def test_a_failed_login_says_why_and_keeps_the_old_one(way, config_path, fake_moodle, log_in, requests, reasons):
    before = config_path.read_bytes()

    login = log_in(way, fake_moodle.base_url)

    assert not login.is_successful
    assert reasons[way.name] in login.shown
    # The window looks for encryption first, so it can ask for the settings twice.
    assert [name for name, _ in groupby(names_of(fake_moodle.requests))] == requests
    assert config_path.read_bytes() == before
    assert WRITES_THE_CONFIG not in login.shown
    secrets = (WRONG_PASSWORD, REFUSED_TOKEN, 'TmV2ZXI=', TOKEN, answer_of(fake_moodle.base_url).partition('=')[2][:-4])
    assert [secret for secret in secrets if secret in login.shown] == []


def test_a_login_that_is_killed_while_it_is_saved_leaves_the_old_one(workdir, fake_moodle):
    config_path = write_config(workdir, fake_moodle, **OLD_LOGIN)
    before = config_path.read_bytes()
    killed = 'import os\nos.replace = lambda *_: os._exit(9)\n'

    result = run_cli('--path', str(workdir), '--new-token', '--token', TOKEN, prepare=killed)

    assert result.returncode == 9
    assert config_path.read_bytes() == before
