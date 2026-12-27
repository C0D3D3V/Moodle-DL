"""Which URLs may be requested, and that every HTTP client asks before each request and redirect."""

import asyncio
from io import StringIO

import aiohttp
import pytest
from pytest_httpserver import HTTPServer
from yt_dlp.networking.exceptions import RequestError

from moodle_dl.downloader.guarded_clients import GuardedYoutubeDL, trace_config_of_guard
from moodle_dl.moodle.page_guard import MoodlePageGuard, MoodlePageRefusedError
from moodle_dl.types import MoodleURL

SITE = MoodleURL(use_http=False, domain='moodle.example.org', path='/m/')
ROOT_SITE = MoodleURL(use_http=False, domain='moodle.example.org', path='/')


def is_refused(guard, url):
    try:
        guard.check(url)
    except MoodlePageRefusedError:
        return True
    return False


@pytest.mark.parametrize(
    'path',
    [
        '',
        'index.php',
        'my/',
        'my',
        'course/',
        'course/view.php?id=2',
        'course/section.php?id=2',
        'course/5/overview',
        'mod/page/view.php?id=1',
        'mod/lti/launch.php?id=1',
        'mod/folder/download_folder.php?id=1',
        'mod/forum/discuss.php?d=1',
        'mod/unknownplugin/anything.php',
        'local/plugin/',
        'user/profile.php',
        'r.php/course/5',
        '/mod//page//view.php?id=1',
        'pix/../mod/page/view.php?id=1',
        'pluginfile.php/../mod/page/view.php?id=1',
        'mod/page/view%2Ephp?id=1',
        'mod/page/VIEW.PHP?id=1',
        'Mod/page/view.php?id=1',
        'MOD/forum/discuss.php?d=1',
        'Course/',
        'old/mod/page/view.php?id=1',
        'course/downloadcontent.php?contextid=1&download=1',
        'mod/page/view.php/file.pdf',
    ],
)
def test_pages_of_the_site_are_refused(path):
    assert is_refused(MoodlePageGuard(SITE), SITE.url_base + path)
    assert is_refused(MoodlePageGuard(ROOT_SITE), ROOT_SITE.url_base + path)


@pytest.mark.parametrize(
    'path',
    [
        'pluginfile.php/42/mod_resource/content/1/view.php',
        'webservice/pluginfile.php/42/mod_page/content/index.html?token=x',
        'draftfile.php/5/user/draft/1/a.png',
        'theme/image.php/boost/core/1/icon',
        'filter/tex/pix.php/0123456789abcdef.png',
        'filter/algebra/pix.php/0123456789abcdef.gif',
        'calendar/export_execute.php?userid=7&authtoken=x&preset_what=all',
        'rss/file.php/42/token/mod_forum/1/rss.xml',
        'user/grouppix.php/5/f1.jpg',
        'mod/page/pix/icon.png',
        'user/preferences.php',
        'login/index.php',
    ],
)
def test_files_and_login_pages_of_the_site_are_allowed(path):
    assert not is_refused(MoodlePageGuard(SITE), SITE.url_base + path)
    assert not is_refused(MoodlePageGuard(ROOT_SITE), ROOT_SITE.url_base + path)


@pytest.mark.parametrize(
    'url',
    [
        'http://moodle.example.org/m/mod/page/view.php?id=1',
        'https://MOODLE.example.org:443/m/mod/page/view.php?id=1',
        'https://moodle.example.org/M/mod/page/view.php?id=1',
        'https://moodle.example.org./m/mod/page/view.php?id=1',
        'https://someone@moodle.example.org/m/mod/page/view.php?id=1',
        '//moodle.example.org/m/mod/page/view.php?id=1',
    ],
)
def test_other_spellings_of_the_site_are_recognised(url):
    assert is_refused(MoodlePageGuard(SITE), url)


@pytest.mark.parametrize('domain', ['m\u00fcnchen.example', 'xn--mnchen-3ya.example'])
@pytest.mark.parametrize('host', ['m\u00fcnchen.example', 'M\u00dcNCHEN.example', 'xn--mnchen-3ya.example'])
def test_site_with_special_characters_in_its_name_is_recognised(domain, host):
    guard = MoodlePageGuard(MoodleURL(use_http=False, domain=domain, path='/'))

    assert is_refused(guard, f'https://{host}/mod/forum/discuss.php?d=1')


@pytest.mark.parametrize(
    'url',
    [
        'https://moodle.example.org/wiki/Main',
        'https://moodle.example.org/forum/viewtopic.php?t=1',
        'https://moodle.example.org:8443/mod/',
        'https://other.example.org/',
        'mailto:someone@example.org',
        'http://[broken/mod/page/view.php',
        'https://host:port/mod/page/view.php',
    ],
)
def test_urls_that_do_not_belong_to_the_site_are_allowed(url):
    assert not is_refused(MoodlePageGuard(SITE, sends_cookies_to=lambda url: True), url)


def test_another_application_next_to_moodle_is_allowed():
    guard = MoodlePageGuard(ROOT_SITE)

    assert not is_refused(guard, 'https://moodle.example.org/wiki/Main')
    assert not is_refused(guard, 'https://moodle.example.org/phpbb/viewtopic.php?t=1')


@pytest.mark.parametrize('path', ['mod/page/view.php?id=1', 'old/mod/lti/launch.php?id=1', 'course/view.php?id=1'])
def test_view_pages_of_another_moodle_are_refused_only_with_cookies(path):
    url = 'https://other.example.org/' + path

    assert is_refused(MoodlePageGuard(SITE, sends_cookies_to=lambda url: True), url)
    assert not is_refused(MoodlePageGuard(SITE, sends_cookies_to=lambda url: False), url)


def test_opt_in_allows_only_the_pages_of_that_activity_type():
    guard = MoodlePageGuard(SITE, opted_in_mod='kalvidres')

    assert not is_refused(guard, SITE.url_base + 'mod/kalvidres/view.php?id=1')
    assert not is_refused(guard, SITE.url_base + 'mod/kalvidres/lti_launch.php?courseid=1')
    assert is_refused(guard, SITE.url_base + 'mod/lti/view.php?id=1')
    assert is_refused(guard, SITE.url_base + 'mod/kalvidres/../page/view.php?id=1')
    assert is_refused(guard, SITE.url_base + 'course/view.php?id=1')


def test_error_message_contains_no_query_and_no_login():
    with pytest.raises(MoodlePageRefusedError) as error:
        MoodlePageGuard(SITE).check('https://name:secret@moodle.example.org/m/mod/page/view.php?id=1&sesskey=secret')

    assert 'https://moodle.example.org/m/mod/page/view.php' in str(error.value)
    assert 'secret' not in str(error.value)


@pytest.fixture
def moodle(httpserver):
    httpserver.expect_request('/mod/page/view.php').respond_with_data('page')
    return httpserver


@pytest.fixture
def guard(moodle):
    return MoodlePageGuard(MoodleURL(use_http=True, domain=f'{moodle.host}:{moodle.port}', path='/'))


@pytest.fixture
def redirecting_url(moodle):
    "A link of another site that leads to a Moodle page."
    with HTTPServer(host='localhost', port=0) as other_site:
        other_site.expect_request('/short').respond_with_data(
            status=302, headers={'Location': moodle.url_for('/mod/page/view.php?id=1')}
        )
        yield other_site.url_for('/short')


def test_aiohttp_asks_before_the_request_and_before_a_redirect(moodle, guard, redirecting_url):
    async def get(url):
        async with aiohttp.ClientSession(trace_configs=[trace_config_of_guard(guard)]) as session:
            await session.get(url)

    for url in (moodle.url_for('/mod/page/view.php?id=1'), redirecting_url):
        with pytest.raises(MoodlePageRefusedError):
            asyncio.run(get(url))

    assert moodle.log == []


@pytest.mark.parametrize('client', ['Requests', 'Urllib'])
def test_yt_dlp_asks_before_the_request_and_before_a_redirect(moodle, guard, redirecting_url, client):
    ydl = GuardedYoutubeDL({'quiet': True, 'cookiefile': StringIO('# Netscape HTTP Cookie File\n')}, guard)
    handlers = ydl._request_director.handlers
    for name in set(handlers) - {client}:
        del handlers[name]

    for url in (moodle.url_for('/mod/page/view.php?id=1'), redirecting_url):
        with pytest.raises(RequestError, match='was not opened'):
            ydl.urlopen(url)

    assert moodle.log == []
