"""Errors and addresses are shown without credentials."""

import aiohttp
import pytest
import requests
from multidict import CIMultiDict, CIMultiDictProxy
from werkzeug import Response
from yarl import URL

from moodle_dl.censoring import censor, censor_fields
from moodle_dl.error_text import describe_address, describe_error, describe_traceback, shorten_addresses
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError
from moodle_dl.notifications.discord.discord_shooter import DiscordShooter
from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter
from tests.conftest import load_configured, run_cli

SECRET = 'secret0that1nobody2has3registered'


def aiohttp_error(message='Not Found'):
    headers = CIMultiDictProxy(CIMultiDict({'Cookie': SECRET, 'Set-Cookie': SECRET}))
    url = URL(f'https://moodle.invalid/a.pdf?key={SECRET}')
    request_info = aiohttp.RequestInfo(url, 'GET', headers, url)
    return aiohttp.ClientResponseError(request_info, (), status=404, message=message, headers=headers)


def error_of(call) -> Exception:
    with pytest.raises(Exception) as raised:
        call()
    return raised.value


@pytest.mark.parametrize(
    ('address', 'described'),
    [
        ('https://moodle.invalid/view.php?id=1#top', 'https://moodle.invalid/view.php?...'),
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
        (f'a.php?id=1&amp;sesskey={SECRET}&amp;b=2', 'a.php?id=1&amp;sesskey=[censored]&amp;b=2'),
        (f'https://user:{SECRET}@moodle.invalid/a', 'https://[censored]@moodle.invalid/a'),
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

    with pytest.raises(RequestRejectedError) as raised:
        helper.get_login({'username': 'student', 'password': 'a'})

    text = str(raised.value)
    assert '500' in text
    assert f'{fake_moodle.base_url}login/token.php' in text
    assert 'Out of order' in text
    assert SECRET not in text


def test_refused_notification_is_reported_without_headers(httpserver, monkeypatch):
    failing_site(httpserver, '/hook')
    monkeypatch.setattr(TelegramShooter, 'API_URL', httpserver.url_for('').rstrip('/'))
    httpserver.expect_request('/bot123:telegram-token/sendMessage').respond_with_response(
        Response('Out of order', status=500, headers={'Set-Cookie': SECRET})
    )

    errors = [
        error_of(lambda: DiscordShooter(httpserver.url_for('/hook')).send_msg('Hello')),
        error_of(lambda: TelegramShooter('123:telegram-token', '1').send('Hello')),
    ]

    for error in errors:
        assert '500' in str(error)
        assert 'Out of order' in str(error)
        assert SECRET not in str(error)


def test_cli_login_does_not_print_cookies_of_a_failed_request(workdir, fake_moodle, httpserver):
    load_configured(workdir, fake_moodle)
    failing_site(httpserver, '/login/token.php')

    result = run_cli('--path', str(workdir), '--new-token', '-u', 'student', '-pw', 'a', '--verbose')

    output = result.stdout + result.stderr
    assert 'Login Failed' in output
    assert SECRET not in output


def test_cli_asks_again_for_an_address_that_is_none_and_does_not_repeat_it(workdir, monkeypatch, capsys):
    from moodle_dl.cli.moodle_wizard import MoodleWizard

    answers = iter([f'https://moodledl://token={SECRET}', 'https://moodle.invalid'])
    monkeypatch.setattr('builtins.input', lambda _prompt: next(answers))

    address = MoodleWizard(None, None).interactively_get_moodle_url(use_stored_url=False)

    assert address.url_base == 'https://moodle.invalid/'
    output = ''.join(capsys.readouterr())
    assert 'This is not an address of a Moodle' in output
    assert SECRET not in output
