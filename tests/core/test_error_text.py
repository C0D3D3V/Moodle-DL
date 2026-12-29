"""Errors and addresses are shown without credentials."""

import asyncio
import logging

import aiohttp
import pytest
import requests
from multidict import CIMultiDict, CIMultiDictProxy
from werkzeug import Response
from yarl import URL

from moodle_dl.censoring import censor, censor_fields
from moodle_dl.error_text import (
    describe_address,
    describe_answer,
    describe_error,
    describe_traceback,
    shorten_addresses,
)
from moodle_dl.main import run_main
from moodle_dl.moodle.request_helper import BadStatusError, RequestHelper
from moodle_dl.notifications.discord.discord_shooter import DiscordShooter
from moodle_dl.notifications.ntfy.ntfy_shooter import NtfyShooter
from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter
from tests.conftest import call_async, load_configured, run_cli
from tests.run_time import check_that_work_grows_with_length

SECRET = 'secret0that1nobody2has3registered'


FILE = 'https://moodle.invalid/a.pdf?...'


def aiohttp_error(message='Not Found', status=404):
    headers = CIMultiDictProxy(CIMultiDict({'Cookie': SECRET, 'Set-Cookie': SECRET}))
    url = URL(f'https://moodle.invalid/a.pdf?key={SECRET}')
    request_info = aiohttp.RequestInfo(url, 'GET', headers, url)
    return aiohttp.ClientResponseError(request_info, (), status=status, message=message, headers=headers)


def error_of(call) -> Exception:
    with pytest.raises(Exception) as raised:
        call()
    return raised.value


@pytest.mark.parametrize(
    ('address', 'described'),
    [
        ('https://moodle.invalid/view.php?id=1', 'https://moodle.invalid/view.php?id=1'),
        (f'https://moodle.invalid/view.php?id=1&key={SECRET}#top', 'https://moodle.invalid/view.php?id=1&...'),
        (f'https://moodle.invalid/view.php?id={SECRET}', 'https://moodle.invalid/view.php?...'),
        ('socks5://proxy.invalid:1080', 'socks5://proxy.invalid:1080'),
        (f'http://user:{SECRET}@moodle.invalid:8080/a', 'http://moodle.invalid:8080/a'),
        ('https://[::1]/a', 'https://[::1]/a'),
        (
            f'https://moodle.invalid/tokenpluginfile.php/{SECRET}/1/a.png',
            'https://moodle.invalid/tokenpluginfile.php/[censored]/1/a.png',
        ),
        (f'moodledl://token={SECRET}', 'moodledl://...'),
        (f'https://moodle.invalid:{SECRET}/', 'an unreadable address'),
    ],
)
def test_address_is_described_by_host_and_path(address, described):
    assert describe_address(address) == described


@pytest.mark.parametrize(
    ('error', 'described'),
    [
        (aiohttp_error(), '404 Not Found: https://moodle.invalid/a.pdf?...'),
        (
            aiohttp_error(f"Got more than 8190 bytes when reading: b'Set-Cookie: {SECRET}'."),
            '404 Got more than 8190 bytes when reading: https://moodle.invalid/a.pdf?...',
        ),
        (aiohttp_error(f"Invalid HTTP header: 'Set-Cookie: {SECRET}'"), f'404 Invalid HTTP header: {FILE}'),
        (aiohttp_error(f'see https://m.invalid/?key={SECRET}'), f'404 see https://m.invalid/?...: {FILE}'),
        (aiohttp_error("Klub'x' down"), f"404 Klub'x' down: {FILE}"),
        (aiohttp_error('', status=0), f'ClientResponseError: {FILE}'),
        (aiohttp_error(None), 'ClientResponseError'),
        (aiohttp.InvalidURL(SECRET), 'The address is not valid (InvalidURL)'),
        (error_of(lambda: requests.get(SECRET, timeout=1)), 'The address is not valid (MissingSchema)'),
        (error_of(lambda: requests.get(f'moodledl://{SECRET}', timeout=1)), 'The address is not valid (InvalidSchema)'),
        (TimeoutError(), 'TimeoutError'),
        (RuntimeError(f'See https://moodle.invalid/a?b={SECRET}.'), 'See https://moodle.invalid/a?...'),
    ],
    ids=lambda value: type(value).__name__,
)
def test_error_is_described_without_headers_and_query(error, described):
    assert describe_error(error) == described


def test_failed_connection_is_described_without_the_query():
    error = error_of(lambda: requests.get(f'http://127.0.0.1:1/login.php?key={SECRET}', timeout=1))

    assert '/login.php?... (Caused by' in describe_error(error)
    assert SECRET not in describe_error(error)


def test_traceback_names_the_cause_without_headers_and_query():
    def fail():
        try:
            raise aiohttp_error()
        except aiohttp.ClientError as error:
            raise RuntimeError('The download failed') from error

    text = describe_traceback(error_of(fail))

    assert 'in fail' in text
    assert 'RuntimeError: The download failed' in text
    assert 'ClientResponseError: 404 Not Found: https://moodle.invalid/a.pdf?...' in text
    assert SECRET not in text


@pytest.mark.parametrize(
    ('text', 'censored'),
    [
        (f'moodledl://token={SECRET}', 'moodledl://token=[censored]'),
        (f'moodledl://token=ab/cd+{SECRET}==', 'moodledl://token=[censored]'),
        (f'token=ab%2Fcd{SECRET}', 'token=[censored]'),
        (f'a.php?id=1&amp;sesskey={SECRET}&amp;b=2', 'a.php?id=1&amp;sesskey=[censored]&amp;b=2'),
        (f'https://user:{SECRET}@moodle.invalid/a', 'https://[censored]@moodle.invalid/a'),
        (f'authtoken={SECRET}&x=1', 'authtoken=[censored]&x=1'),
        (f'"sesskey":"{SECRET}"', '"sesskey":"[censored]"'),
        (f'{{"token": "{SECRET}", "id": 1}}', '{"token": "[censored]", "id": 1}'),
        (f'{{\\"privatetoken\\":\\"{SECRET}\\"}}', '{\\"privatetoken\\":\\"[censored]\\"}'),
        (f"{{'MoodleSession': '{SECRET}'}}", "{'MoodleSession': '[censored]'}"),
        (f'tokenpluginfile.php\\/{SECRET}\\/1', 'tokenpluginfile.php\\/[censored]\\/1'),
        (f'Set-Cookie:  \ta={SECRET}', 'Set-Cookie:  \t[censored]'),
        ('"tokens": "a", "passwordrequired": "yes"', '"tokens": "a", "passwordrequired": "yes"'),
        (f'%2Ftokenpluginfile.php%2F{SECRET}%2F1', '%2Ftokenpluginfile.php%2F[censored]%2F1'),
        (f'/rss/file.php/17/{SECRET}/mod_forum/3/rss.xml', '/rss/file.php/17/[censored]/mod_forum/3/rss.xml'),
        (f'MoodleSessionuni={SECRET}; path=/', 'MoodleSessionuni=[censored]; path=/'),
        (f'Set-Cookie: sso="{SECRET}"; path=/\nServer: a', 'Set-Cookie: [censored]\nServer: a'),
        (f"<Headers('Cookie': 'sso={SECRET}')>", "<Headers('Cookie': '[censored]"),
        ("{'password': \"ab'cdefgh\", 'a': 1}", "{'password': \"[censored]\", 'a': 1}"),
        ("{'password': 'a\\'b\"cdefgh', 'a': 1}", "{'password': '[censored]', 'a': 1}"),
        ('{"password": "a\\"bcdefgh\\\\", "a": 1}', '{"password": "[censored]", "a": 1}'),
        ('{\\"token\\":\\"\\",\\"name\\":\\"x\\"}', '{\\"token\\":\\"\\",\\"name\\":\\"x\\"}'),
        ("{'password': '', 'name': 'x'}", "{'password': '', 'name': 'x'}"),
        ('This site needs a cookie: please allow it', 'This site needs a cookie: please allow it'),
        ('token_received=True, https://site.invalid/@user', 'token_received=True, https://site.invalid/@user'),
    ],
)
def test_secrets_in_addresses_are_censored_also_if_nobody_registered_them(text, censored):
    assert censor(text) == censored


def test_only_fields_with_a_value_are_censored():
    answer = {'quizzes': [{'id': 1, 'password': SECRET}, {'id': 2, 'password': ''}], 'key': 'harmless'}

    assert censor_fields(answer) == {
        'quizzes': [{'id': 1, 'password': '[censored]'}, {'id': 2, 'password': ''}],
        'key': 'harmless',
    }
    assert censor_fields({'key': SECRET}, frozenset({'key'})) == {'key': '[censored]'}


def test_plain_text_stays_as_it_is():
    assert shorten_addresses('Lecture 1: a? b & c') == 'Lecture 1: a? b & c'


def failing_site(httpserver, path):
    httpserver.clear()
    httpserver.expect_request(path).respond_with_response(
        Response('Out of order', status=500, headers={'Set-Cookie': f'MoodleSession={SECRET}'})
    )


def test_refused_request_is_reported_with_status_and_path_but_without_headers(workdir, fake_moodle, httpserver):
    config, opts = load_configured(workdir, fake_moodle)
    failing_site(httpserver, '/login/token.php')
    helper = RequestHelper(config, opts, config.get_moodle_URL(), None)

    with pytest.raises(BadStatusError) as raised:
        helper.get_login({'username': 'student', 'password': 'a'})

    text = str(raised.value)
    assert '500' in text
    assert f'{fake_moodle.base_url}login/token.php' in text
    assert 'Answer: text/plain, 12 bytes' in text
    assert SECRET not in text


def test_refused_notification_is_reported_without_headers(httpserver, monkeypatch):
    failing_site(httpserver, '/hook')
    monkeypatch.setattr(TelegramShooter, 'API_URL', httpserver.url_for('').rstrip('/'))
    httpserver.expect_request('/bot123:telegram-token/sendMessage').respond_with_response(
        Response('Out of order', status=500, headers={'Set-Cookie': SECRET})
    )

    errors = [
        error_of(lambda: DiscordShooter(httpserver.url_for('/hook')).send({'content': 'Hello'})),
        error_of(lambda: TelegramShooter('123:telegram-token', '1').send('Hello')),
        error_of(lambda: NtfyShooter('moodle', httpserver.url_for('/hook')).send('', 'Hello')),
    ]

    for error in errors:
        assert '500' in str(error)
        assert 'Answer: text/plain, 12 bytes' in str(error)
        assert SECRET not in str(error)


def test_cli_login_does_not_print_cookies_of_a_failed_request(workdir, fake_moodle, httpserver):
    load_configured(workdir, fake_moodle)
    failing_site(httpserver, '/login/token.php')

    result = run_cli('--path', str(workdir), '--new-token', '-u', 'student', '-pw', 'a', '--verbose')

    output = result.stdout + result.stderr
    assert 'The server answered with the HTTP status 500' in output
    assert SECRET not in output


def test_cli_asks_again_for_an_address_that_is_none_and_does_not_repeat_it(configured, monkeypatch, capsys):
    from moodle_dl.cli import moodle_wizard
    from moodle_dl.core.site_check import SiteCheck, parse_address
    from moodle_dl.types import MoodleURL

    answers = iter([f'https://moodledl://token={SECRET}', 'moodle.invalid'])
    monkeypatch.setattr('builtins.input', lambda _prompt: next(answers))

    site = MoodleURL(False, 'moodle.invalid', '/')
    monkeypatch.setattr(
        moodle_wizard, 'check_site', lambda _session, address, **_: SiteCheck(parse_address(address), '', 'Moodle')
    )
    monkeypatch.setattr(moodle_wizard, '_is_terminal', lambda: True)
    monkeypatch.setattr(moodle_wizard.MoodleWizard, '_save_given_token', lambda _, found: logins.append(found.site))
    config, opts = configured
    opts.token = SECRET
    logins = []

    moodle_wizard.MoodleWizard(config, opts).interactively_acquire_token()

    assert logins == [site]
    output = ''.join(capsys.readouterr())
    assert 'This is a key to your account and not an address.' in output
    assert SECRET not in output


@pytest.mark.parametrize(
    ('text', 'shortened'),
    [
        (f'(https://moodle.invalid/a?key={SECRET}), b', '(https://moodle.invalid/a?...), b'),
        (f'https://moodle.invalid/Script(1).pdf?key={SECRET}', 'https://moodle.invalid/Script(1).pdf?...'),
        (f'https://moodle.invalid/a?x=[1]&key={SECRET}', 'https://moodle.invalid/a?...'),
        (f'https://[::1]:80/a?key={SECRET}', 'https://[::1]:80/a?...'),
        (f'http://user:a({SECRET}@moodle.invalid/a', 'http://moodle.invalid/a'),
        (f'Failed...https://moodle.invalid/a?key={SECRET}', 'Failed...https://moodle.invalid/a?...'),
        ('https://moodle.invalid/a?wsfunction=core_a&...', 'https://moodle.invalid/a?wsfunction=core_a&...'),
    ],
)
def test_addresses_in_a_text_are_shortened(text, shortened):
    assert shorten_addresses(text) == shortened


@pytest.mark.parametrize(
    'part',
    [
        'a',
        'a.',
        ' ',
        '://',
        'a://',
        'url: /',
        'token',
        'token=',
        '0123456789abcdef',
        'http://a?',
        '(',
        '[',
        '"',
        'Cookie:',
        '"token',
        '"token": ',
        '"token":"',
        '"token":"\\\\',
        'MoodleSession',
        'https://a@',
        'a=&',
        'rss/file.php/1',
    ],
)
def test_long_answers_of_a_server_are_described_quickly(part):
    def describe(length):
        text = (part * length)[:length]
        for described in (text, f'https://{text}', f'https://moodle.invalid/a?{text}'):
            shorten_addresses(described)
        describe_error(aiohttp_error(text))

    check_that_work_grows_with_length(describe)


def test_failed_call_names_its_function_in_the_error_and_in_the_log(workdir, fake_moodle, httpserver, caplog):
    config, opts = load_configured(workdir, fake_moodle)
    failing_site(httpserver, '/webservice/rest/server.php')
    helper = RequestHelper(config, opts, config.get_moodle_URL(), config.get_token())
    caplog.set_level(logging.DEBUG)

    asynchronous = error_of(lambda: asyncio.run(call_async(helper, 'mod_quiz_get_quizzes_by_courses')))
    synchronous = error_of(lambda: helper.post('core_webservice_get_site_info'))

    assert 'wsfunction=mod_quiz_get_quizzes_by_courses' in str(asynchronous)
    assert 'wsfunction=core_webservice_get_site_info' in str(synchronous)


def test_error_without_a_message_is_reported_with_its_place(workdir, fake_moodle, monkeypatch, capsys):
    config, opts = load_configured(workdir, fake_moodle)

    async def fail_somewhere(*_args):
        raise AssertionError

    monkeypatch.setattr('moodle_dl.moodle.moodle_service.MoodleService.fetch_state', fail_somewhere)

    with pytest.raises(AssertionError):
        run_main(config, opts)

    output = capsys.readouterr().out
    assert 'in fail_somewhere' in output
    assert 'AssertionError: AssertionError\n' in output


SEND_BROKEN_HEADERS = """
import socket, threading
import requests
server = socket.create_server(('127.0.0.1', 0))
def answer():
    connection, _ = server.accept()
    connection.recv(65536)
    connection.sendall(
        b'HTTP/1.1 200 OK\\r\\nContent-Length: 2\\r\\nbroken line\\r\\n'
        b'Set-Cookie: SSO=SECRET\\r\\nX-Key: SECRET\\r\\n\\r\\nOK'
    )
    connection.close()
threading.Thread(target=answer, daemon=True).start()
import moodle_dl.main
def ask(config, opts):
    requests.get(f'http://127.0.0.1:{server.getsockname()[1]}/login.php?key=SECRET', timeout=10)
moodle_dl.main.choose_task = ask
"""


@pytest.mark.parametrize('flags', [[], ['--verbose']], ids=['normal', 'verbose'])
def test_unreadable_headers_of_an_answer_are_not_logged(workdir, fake_moodle, flags):
    load_configured(workdir, fake_moodle)

    prepare = SEND_BROKEN_HEADERS.replace('SECRET', SECRET)
    result = run_cli('--path', str(workdir), '--log-to-file', *flags, prepare=prepare)

    log = (workdir / 'MoodleDL.log').read_text(encoding='utf-8')
    assert result.returncode == 0, result.stderr
    assert 'Some headers in the answer of http://127.0.0.1:' in log
    # urllib3 itself logs the address of each request with --verbose.
    lines = [line for line in (log + result.stdout + result.stderr).splitlines() if '"GET /login.php' not in line]
    assert SECRET not in '\n'.join(lines)


@pytest.mark.parametrize('status', [203, 500])
@pytest.mark.parametrize(
    'answer',
    [
        {'token': SECRET, 'privatetoken': SECRET},
        {'userprivateaccesskey': SECRET, 'sitename': 'A'},
        {'key': SECRET, 'autologinurl': 'https://moodle.invalid/'},
    ],
    ids=['login', 'site info', 'autologin'],
)
def test_answer_with_another_status_is_not_quoted(workdir, fake_moodle, httpserver, answer, status):
    config, opts = load_configured(workdir, fake_moodle)
    httpserver.clear()
    httpserver.expect_request('/login/token.php').respond_with_json(answer, status=status)
    httpserver.expect_request('/webservice/rest/server.php').respond_with_json(answer, status=status)
    helper = RequestHelper(config, opts, config.get_moodle_URL(), config.get_token())

    # str() shows the text before it is censored.
    texts = [str(error_of(lambda: helper.get_login({}))), str(error_of(lambda: helper.post('any_function')))]

    for text in texts:
        assert f'HTTP status {status}' in text
        assert 'Answer: application/json, ' in text
        assert SECRET not in text


@pytest.mark.parametrize(
    ('answer', 'described'),
    [
        ({'error': 'It broke', 'errorcode': 'broken', 'debuginfo': SECRET}, 'It broke (broken)'),
        (
            {'exception': 'x', 'errorcode': 'broken', 'message': f'See https://m.invalid/?key={SECRET}'},
            'See https://m.invalid/?... (broken)',
        ),
        ({'ok': False, 'error_code': 403, 'description': 'bot was blocked'}, 'bot was blocked (403)'),
        ({'message': 'Unknown Webhook', 'code': 10015}, 'Unknown Webhook (10015)'),
        ({'message': 'a' * 5000}, 'a' * 300),
        ({'message': [SECRET]}, 'application/json, '),
    ],
)
def test_error_object_is_described_by_its_message_and_code(httpserver, answer, described):
    httpserver.expect_request('/').respond_with_json(answer, status=500)

    assert describe_answer(requests.get(httpserver.url_for('/'), timeout=10)).startswith(described)


def test_error_of_moodle_does_not_show_its_debug_information(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle)
    fake_moodle.ws['any_function'] = {
        'error': 'It broke',
        'errorcode': 'broken',
        'debuginfo': SECRET,
        'stacktrace': SECRET,
    }
    helper = RequestHelper(config, opts, config.get_moodle_URL(), config.get_token())

    text = str(error_of(lambda: helper.post('any_function')))

    assert 'It broke (Error code: broken)' in text
    assert SECRET not in text
