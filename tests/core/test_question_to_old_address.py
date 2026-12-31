"What an address of the archive answers to the question whether this Moodle was there"

import asyncio
import json
import threading

import pytest
from werkzeug import Response

from moodle_dl.moodle import question_to_old_address
from moodle_dl.moodle.question_to_old_address import OldAddressAnswer, ask_old_address
from tests.conftest import load_configured
from tests.moved_moodle import many_names, parse

OLD, NEW, THIRD = (f'http://{name}.example:{{http_port}}' for name in ('old', 'new', 'third'))
OLD_HTTPS, NEW_HTTPS = (f'https://{name}.example:{{https_port}}' for name in ('old', 'new'))
HERE, OTHER, UNKNOWN = OldAddressAnswer.MOVED_HERE, OldAddressAnswer.OTHER_MOODLE, OldAddressAnswer.UNKNOWN


@pytest.fixture
def names(monkeypatch):
    with many_names(monkeypatch) as names:
        names.are_running = False
        for template in (OLD, NEW, THIRD, OLD_HTTPS, NEW_HTTPS):
            names.add_moodle(names.address(template))
        yield names


@pytest.fixture
def ask(names, workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle)
    opts.skip_cert_verify = True

    def ask(old=OLD, new=NEW):
        old, new = (parse(names.address(template)) for template in (old, new))
        return asyncio.run(ask_old_address(config, opts, old, [new]))

    return ask


@pytest.mark.parametrize(
    ('answer', 'expected'),
    [
        ({'wwwroot': NEW}, HERE),
        ({'wwwroot': NEW + '/'}, HERE),
        ({'wwwroot': 'HTTP://WWW.New.example:{http_port}'}, HERE),
        ({'wwwroot': NEW, 'maintenanceenabled': 1}, HERE),
        ({'wwwroot': OLD}, OTHER),
        # It has moved, but nobody knows whether the third one is this one or leads here.
        ({'wwwroot': THIRD}, UNKNOWN),
        ({'wwwroot': NEW + '/archive'}, UNKNOWN),
        ({'wwwroot': OLD, 'maintenanceenabled': 1}, UNKNOWN),
        ({'wwwroot': OLD, 'maintenanceenabled': True}, UNKNOWN),
        ({}, UNKNOWN),
        ({'wwwroot': None}, UNKNOWN),
        ({'wwwroot': ['x']}, UNKNOWN),
        ({'wwwroot': ''}, UNKNOWN),
        ({'wwwroot': 'old.example'}, UNKNOWN),
        ({'wwwroot': 'http://['}, UNKNOWN),
        ({'wwwroot': 'http://old.example:x'}, UNKNOWN),
        ({'error': 'Closed', 'errorcode': 'sitemaintenance'}, UNKNOWN),
        ({'error': 'Closed', 'errorcode': 5}, UNKNOWN),
    ],
)
def test_the_moodle_that_answers_says_where_it_is(ask, names, answer, expected):
    names.public_config_of[names.address(OLD)] = {
        key: names.address(value) if isinstance(value, str) and key == 'wwwroot' else value
        for key, value in answer.items()
    }

    assert ask() is expected


@pytest.mark.parametrize(
    'answer',
    [
        Response('Not here', status=404),
        Response('Closed', status=503),
        Response('<html>Home of the university</html>'),
        Response(''),
        Response('null'),
        Response('[]'),
        Response('[[1]]'),
        Response(b'\xff\xfe'),
        Response('[' * 100_000),
        Response('x' * 2_000_000),
    ],
    ids=lambda answer: f'{answer.status_code} {answer.get_data()[:20]}',
)
def test_an_answer_that_is_not_of_a_moodle_says_nothing(ask, names, answer):
    names.public_config_of[names.address(OLD)] = answer

    assert ask() is UNKNOWN


@pytest.mark.parametrize(('old', 'new'), [(OLD, NEW), (OLD, NEW_HTTPS), (OLD_HTTPS, NEW_HTTPS), (OLD_HTTPS, NEW)])
@pytest.mark.parametrize('status', [301, 302, 303, 307, 308])
@pytest.mark.parametrize('path', ['', '/', '/login/index.php', '/lib/ajax/service-nologin.php'])
def test_a_redirect_leads_to_the_moodle_of_today(ask, names, old, new, status, path):
    "Also if nothing usable answers there, for example the front page"
    headers = {'Location': names.address(new) + path}
    names.public_config_of[names.address(old)] = Response(status=status, headers=headers)

    assert ask(old, new) is HERE


def test_a_redirect_to_another_moodle_or_website_does_not(ask, names):
    names.target_of[names.address(OLD)] = names.address(THIRD)
    assert ask() is UNKNOWN

    names.let_run(names.site_of[names.address(THIRD)])
    assert ask() is OTHER


def test_redirects_without_an_end_say_nothing(ask, names):
    names.target_of[names.address(OLD)] = names.address(OLD)

    assert ask() is UNKNOWN
    assert len(names.received) <= 5


@pytest.mark.parametrize(('target', 'expected'), [(NEW, HERE), (THIRD, UNKNOWN)])
def test_a_moodle_that_is_called_by_another_name_leads_to_its_own(ask, names, target, expected):
    names.public_config_of[names.address(OLD)] = {'error': 'Moved', 'errorcode': 'redirecterrordetected'}
    names.site_of[names.address(OLD)].web_login.redirects['/login/index.php'] = (
        names.address(target) + '/login/index.php'
    )

    assert ask() is expected


def test_a_password_of_the_web_server_is_not_sent(ask, names):
    names.public_config_of[names.address(OLD)] = {'wwwroot': names.address(OLD)}

    assert ask('http://kim:secret@old.example:{http_port}') is OTHER
    assert not any('authorization' in text.lower() for _, text in names.received)


@pytest.mark.parametrize('is_led', [False, True])
def test_a_saved_password_of_the_user_is_not_sent(ask, names, tmp_path, monkeypatch, is_led):
    (tmp_path / 'netrc').write_text('default login kim password secret\n')
    monkeypatch.setenv('NETRC', str(tmp_path / 'netrc'))
    names.let_run(names.site_of[names.address(OLD)], names.site_of[names.address(THIRD)])
    if is_led:
        names.target_of[names.address(OLD)] = names.address(THIRD)

    assert ask() is OTHER
    assert len(names.received) == 1 + is_led
    assert not any('authorization' in text.lower() for _, text in names.received)


def test_the_question_does_not_empty_the_log_of_the_responses(names, workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle)
    opts.log_responses = True
    log = workdir / 'responses.log'
    log.write_text('What Moodle has answered before')

    asyncio.run(ask_old_address(config, opts, parse(names.address(OLD)), [parse(names.address(NEW))]))

    assert log.read_text() == 'What Moodle has answered before'


def test_nobody_is_there(ask):
    assert ask('http://127.0.0.1:1') is UNKNOWN


def test_an_address_that_never_answers_ends_the_question(ask, names, monkeypatch):
    monkeypatch.setattr(question_to_old_address, 'SECONDS_FOR_AN_ANSWER', 0.1)

    may_answer = threading.Event()

    def answer_too_late():
        may_answer.wait(30)
        return Response(json.dumps([{'error': False, 'data': {'wwwroot': names.address(NEW)}}]))

    names.public_config_of[names.address(OLD)] = answer_too_late

    try:
        assert ask() is UNKNOWN
    finally:
        may_answer.set()
