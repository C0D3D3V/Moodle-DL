"""Behaviour of third party libraries that Moodle-DL relies on and that an upgrade can change."""

import asyncio
import gzip
import json
import logging
import subprocess
import sys
from io import StringIO
from types import SimpleNamespace

import pytest
import sentry_sdk
from pytest_httpserver import HTTPServer
from werkzeug import Response
from yarl import URL

from moodle_dl.logging_setup import censor, censor_in_logs
from moodle_dl.main import connect_sentry
from moodle_dl.utils import MoodleDLCookieJar, convert_to_aiohttp_cookie_jar
from tests.conftest import load_configured, sync
from tests.fake_moodle import resource_module, section

COOKIES_TXT = '\n'.join(
    [
        '# Netscape HTTP Cookie File',
        'moodle.example.org\tFALSE\t/\tTRUE\t2147483647\tMoodleSession\tsession-value',
        'moodle.example.org\tFALSE\t/moodle/\tTRUE\t2147483647\tMOODLEID\tid-value',
        '.example.org\tTRUE\t/\tTRUE\t2147483647\tSingleSignOn\tsso-value',
        'files.example.org\tFALSE\t/\tTRUE\t1\tExpiredInFile\tstill-tried',
        'localhost.local\tFALSE\t/\tFALSE\t2147483647\tLocalSession\tlocal-value',
        'a b/c\tFALSE\t/\tFALSE\t2147483647\tInvalidHost\tvalue',
        'moodle.example.org\tFALSE\t/\tTRUE\t2147483647\tinvalid name[1]\tvalue',
        'moodle.example.org\tFALSE\t/\tTRUE\t2147483647\t\tvalue-without-name',
        'flag.example.net\tTRUE\t/\tTRUE\t2147483647\tFlagWithoutDot\tvalue',
        '.dot.example.net\tFALSE\t/\tTRUE\t2147483647\tDotWithoutFlag\tvalue',
        'moodle.example.org\tFALSE\t/\tTRUE\tMissingField\tskipped-line-value',
        'moodle.example.org\tFALSE\t/\tTRUE\tnever\tInvalidDate\tskipped-line-value',
        '',
    ]
)


@pytest.mark.parametrize(
    'url, expected_names',
    [
        ('https://moodle.example.org/', {'MoodleSession', 'SingleSignOn'}),
        ('https://moodle.example.org/moodle/mod/page/view.php?id=1', {'MoodleSession', 'MOODLEID', 'SingleSignOn'}),
        ('https://sub.moodle.example.org/', {'SingleSignOn'}),
        ('https://files.example.org/', {'SingleSignOn', 'ExpiredInFile'}),
        ('http://moodle.example.org/', set()),
        ('http://localhost:8000/', {'LocalSession'}),
        ('https://sub.flag.example.net/', {'FlagWithoutDot'}),
        ('https://dot.example.net/', {'DotWithoutFlag'}),
        ('https://sub.dot.example.net/', set()),
        ('https://elsewhere.example.com/', set()),
    ],
)
def test_cookies_of_the_cookie_file_are_sent_only_to_their_site(url, expected_names):
    mozilla_jar = MoodleDLCookieJar(StringIO(COOKIES_TXT))
    mozilla_jar.load(ignore_discard=True, ignore_expires=True)

    async def sent_cookie_names():
        return set(convert_to_aiohttp_cookie_jar(mozilla_jar).filter_cookies(URL(url)))

    assert asyncio.run(sent_cookie_names()) == expected_names


@pytest.fixture
def sentry_events(httpserver):
    bodies = []

    def record(request):
        body = request.get_data()
        bodies.append(gzip.decompress(body) if request.headers.get('Content-Encoding') == 'gzip' else body)
        return Response('{}')

    httpserver.expect_request('/api/1/envelope/').respond_with_handler(record)

    def received_events():
        sentry_sdk.flush(timeout=10)
        lines = b'\n'.join(bodies).decode().splitlines()
        return [entry for entry in map(json.loads, lines) if 'event_id' in entry and 'platform' in entry]

    yield received_events
    sentry_sdk.init()


def connect_to(httpserver):
    options = {'sentry_dsn': httpserver.url_for('/1').replace('http://', 'http://publickey@')}
    config = SimpleNamespace(get_property=options.get, get_property_or=options.get)
    assert connect_sentry(config)


def test_sentry_report_contains_neither_local_variables_nor_the_command_line(httpserver, sentry_events, monkeypatch):
    monkeypatch.setattr('sys.argv', ['moodle-dl', '--password', 'argument-value'])
    connect_to(httpserver)
    # Sentry sends the source lines around an error, so the value must not stand here in one piece.
    token = 'token-' + 'value'

    try:
        raise RuntimeError('sync failed')
    except RuntimeError as err:
        sentry_sdk.capture_exception(err)

    [event] = sentry_events()
    assert event['exception']['values'][0]['value'] == 'sync failed'
    assert token not in json.dumps(event)
    assert 'sys.argv' not in event.get('extra', {})


def test_logged_errors_and_the_lines_before_them_reach_sentry_without_secrets(httpserver, sentry_events):
    connect_to(httpserver)
    censor_in_logs('registered-secret')

    logging.getLogger().warning('Request with %s', 'registered-secret')
    logging.getLogger().error('Download failed with %s', 'registered-secret')

    [event] = sentry_events()
    assert event['logentry']['formatted'] == 'Download failed with [censored]'
    assert 'Request with [censored]' in [crumb.get('message') for crumb in event['breadcrumbs']['values']]
    assert 'registered-secret' not in json.dumps(event)


@pytest.mark.parametrize('dsn', [42, True, {'dsn': 'value'}])
def test_a_sentry_dsn_that_is_no_text_is_reported_and_the_run_goes_on(dsn, caplog):
    assert not connect_sentry(SimpleNamespace(get_property=lambda key: dsn))

    assert '"sentry_dsn"' in caplog.text


def add_link(site, url):
    module = resource_module(501, 'Recording', url, 'Recording', 0, 1_700_000_000)
    module['modname'] = 'url'
    module['contents'][0]['type'] = 'url'
    site.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [module])])


def test_video_behind_a_linked_page_is_downloaded_with_yt_dlp(workdir, fake_moodle, capfd, caplog):
    caplog.set_level(logging.INFO)
    (workdir / 'Cookies.txt').write_text(COOKIES_TXT, encoding='utf-8')
    video = b'\x00\x00\x00\x18ftypmp42' + b'v' * 5000
    with HTTPServer() as video_site:
        video_site.expect_request('/lecture').respond_with_data(
            '<html><title>Lecture</title><video src="/lecture.mp4"></video></html>', content_type='text/html'
        )
        video_site.expect_request('/lecture.mp4').respond_with_data(video, content_type='video/mp4')
        add_link(fake_moodle, video_site.url_for('/lecture'))

        _, failed = sync(*load_configured(workdir, fake_moodle, download_linked_files=True))

    assert failed == []
    assert [path.read_bytes() for path in workdir.rglob('*.mp4')] == [video]
    assert 'Skipping line 13 of the cookie file' in caplog.text
    assert 'skipped-line-value' not in caplog.text + ''.join(capfd.readouterr())


def test_values_of_the_cookie_file_are_censored_in_logs(workdir, fake_moodle):
    (workdir / 'Cookies.txt').write_text(COOKIES_TXT, encoding='utf-8')

    load_configured(workdir, fake_moodle)[0].get_cookies_text()

    assert censor('Request with sso-value') == 'Request with [censored]'


def test_linked_file_is_requested_with_the_cookies_of_the_cookie_file(workdir, fake_moodle):
    with HTTPServer(host='127.0.0.1') as file_site:
        file_site.expect_request('/files/script.pdf').respond_with_data(b'%PDF', content_type='application/pdf')
        add_link(fake_moodle, file_site.url_for('/files/script.pdf'))
        (workdir / 'Cookies.txt').write_text(
            '# Netscape HTTP Cookie File\n127.0.0.1\tFALSE\t/files/\tFALSE\t2147483647\tSession\tYWJj/ZA==\n'
        )

        _, failed = sync(*load_configured(workdir, fake_moodle, download_linked_files=True))

        sent_cookies = {(request.method, request.headers.get('Cookie')) for request, _ in file_site.log}
    assert failed == []
    assert sent_cookies == {('HEAD', 'Session=YWJj/ZA=='), ('GET', 'Session=YWJj/ZA==')}


def test_the_extractors_import_nothing_that_yt_dlp_has_deprecated():
    result = subprocess.run(
        [sys.executable, '-W', 'error::DeprecationWarning', '-c', 'import moodle_dl.downloader.extractors'],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr
