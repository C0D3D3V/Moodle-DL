"""Behaviour of third party libraries that Moodle-DL relies on and that an upgrade can change."""

import asyncio
import gzip
import json
import logging
import subprocess
import sys
from io import StringIO
from types import SimpleNamespace

import aiohttp
import brotli
import pytest
import requests
import sentry_sdk
import yt_dlp_ejs
from pytest_httpserver import HTTPServer
from werkzeug import Response
from yarl import URL

from moodle_dl.censoring import register_secret
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.main import connect_sentry
from moodle_dl.moodle.moodle_service import MoodleService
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
        'moodle.example.org\tFALSE\t/\tTRUE\t2147483647.123\tDecimalDate\tvalue',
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
        ('https://moodle.example.org/', {'MoodleSession', 'DecimalDate', 'SingleSignOn'}),
        (
            'https://moodle.example.org/moodle/mod/page/view.php?id=1',
            {'MoodleSession', 'MOODLEID', 'DecimalDate', 'SingleSignOn'},
        ),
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
        decompress = {'gzip': gzip.decompress, 'br': brotli.decompress}.get(
            request.headers.get('Content-Encoding'), bytes
        )
        bodies.append(decompress(body))
        return Response('{}')

    httpserver.expect_request('/api/1/envelope/').respond_with_handler(record)

    def received_events():
        sentry_sdk.flush(timeout=10)
        lines = b'\n'.join(bodies).decode().splitlines()
        return [entry for entry in map(json.loads, lines) if 'event_id' in entry and 'platform' in entry]

    yield received_events
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)


def connect_to(httpserver):
    connect_with(httpserver.url_for('/1').replace('http://', 'http://publickey@'))


def connect_with(dsn):
    options = {'sentry_dsn': dsn}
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
    register_secret('registered-secret')

    logging.getLogger().warning('Request with %s', 'registered-secret')
    logging.getLogger().error('Download failed with %s', 'registered-secret')

    [event] = sentry_events()
    assert event['logentry']['formatted'] == 'Download failed with [censored]'
    assert 'Request with [censored]' in [crumb.get('message') for crumb in event['breadcrumbs']['values']]
    assert 'registered-secret' not in json.dumps(event)


@pytest.mark.usefixtures('sentry_events')
def test_sentry_adds_nothing_to_requests_and_to_child_processes(httpserver):
    # Another host than that of the website, because requests to Sentry itself get no headers
    connect_with('http://publickey@sentry.invalid/1')
    httpserver.expect_request('/').respond_with_data('')

    async def fetch(url):
        async with aiohttp.ClientSession() as session, session.get(url) as response:
            await response.read()

    asyncio.run(fetch(httpserver.url_for('/')))
    requests.get(httpserver.url_for('/'), timeout=60)
    headers_of_requests = [{name.lower() for name in request.headers.keys()} for request, _ in httpserver.log]
    environment = subprocess.run(
        [sys.executable, '-c', 'import os; print(*os.environ)'], capture_output=True, text=True, timeout=60, check=True
    ).stdout

    assert len(headers_of_requests) == 2
    for names in headers_of_requests:
        assert names.isdisjoint({'sentry-trace', 'baggage', 'traceparent'})
    assert 'SENTRY_TRACE' not in environment
    assert 'BAGGAGE' not in environment


def add_link(site, url, name='Recording'):
    module = resource_module(501, name, url, name, 0, 1_700_000_000)
    module['modname'] = 'url'
    module['contents'][0]['type'] = 'url'
    site.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [module])])


def test_video_behind_a_linked_page_is_downloaded_with_yt_dlp(workdir, fake_moodle, capfd, caplog):
    caplog.set_level(logging.INFO)
    (workdir / 'Cookies.txt').write_text(COOKIES_TXT, encoding='utf-8')
    video = b'\x00\x00\x00\x18ftypmp42' + b'v' * 5000
    with HTTPServer(host='127.0.0.1') as video_site:
        video_site.expect_request('/lecture').respond_with_data(
            '<html><title>Lecture</title><video src="/lecture.mp4"></video></html>', content_type='text/html'
        )
        video_site.expect_request('/lecture.mp4').respond_with_data(video, content_type='video/mp4')
        add_link(fake_moodle, video_site.url_for('/lecture'))

        _, failed = sync(*load_configured(workdir, fake_moodle, download_linked_files=True))

    assert failed == []
    assert [path.read_bytes() for path in workdir.rglob('*.mp4')] == [video]
    assert 'Skipping line 14 of the cookie file' in caplog.text
    assert 'skipped-line-value' not in caplog.text + ''.join(capfd.readouterr())


@pytest.mark.parametrize(
    ('restricted', 'ellipsis', 'title'), [(False, '\u2026', '\u00dcbung 1'), (True, '...', 'Ubung_1')]
)
def test_long_name_of_a_video_is_cut_like_all_names(workdir, fake_moodle, restricted, ellipsis, title):
    with HTTPServer(host='127.0.0.1') as video_site:
        video_site.expect_request('/lecture').respond_with_data(
            '<html><title>\u00dcbung 1</title><video src="/lecture.mp4"></video></html>',
            content_type='text/html; charset=utf-8',
        )
        video_site.expect_request('/lecture.mp4').respond_with_data(b'video', content_type='video/mp4')
        add_link(fake_moodle, video_site.url_for('/lecture'), 'v' * 120)
        config, opts = load_configured(
            workdir, fake_moodle, download_linked_files=True, restricted_filenames=restricted
        )
        database = StateRecorder(config, opts)
        courses = asyncio.run(MoodleService(config, opts).fetch_state(database))
        # The download names the video by the rule of the scan, as it names the folders.
        config.set_property('restricted_filenames', not restricted)

        asyncio.run(DownloadService(courses, config, opts, database).run())

    [video] = workdir.rglob('*.mp4')
    assert video.name.startswith('v' * 80)
    assert f'v{ellipsis} - {title}' in video.name


def test_answer_of_moodle_compressed_with_brotli_is_read():
    "yt-dlp brings brotli along, and then aiohttp and requests offer it to every server."
    content = brotli.compress(json.dumps({'functions': []}).encode())
    with HTTPServer(host='127.0.0.1') as server:
        server.expect_request('/').respond_with_data(content, headers={'Content-Encoding': 'br'})

        async def fetch():
            async with aiohttp.ClientSession() as session, session.get(server.url_for('/')) as response:
                return response.request_info.headers['Accept-Encoding'], await response.json(content_type=None)

        offered, answer = asyncio.run(fetch())
        assert requests.get(server.url_for('/'), timeout=60).json() == {'functions': []}

    assert 'br' in offered
    assert answer == {'functions': []}


def test_scripts_for_youtube_are_installed_in_the_version_that_yt_dlp_accepts():
    from yt_dlp.extractor.youtube.jsc._builtin.ejs import EJSBaseJCP

    assert yt_dlp_ejs.version == EJSBaseJCP._SCRIPT_VERSION


def test_linked_file_is_requested_with_the_cookies_of_the_cookie_file(workdir, fake_moodle):
    # Another host than that of Moodle
    with HTTPServer(host='localhost') as file_site:
        file_site.expect_request('/files/script.pdf').respond_with_data(b'%PDF', content_type='application/pdf')
        add_link(fake_moodle, file_site.url_for('/files/script.pdf'))
        (workdir / 'Cookies.txt').write_text(
            '# Netscape HTTP Cookie File\nlocalhost.local\tFALSE\t/files/\tFALSE\t2147483647\tSession\tYWJj/ZA==\n'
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
