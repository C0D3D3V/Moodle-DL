"""Token, password and autologin key never follow a redirect to another server, and the user learns where it leads."""

import asyncio
import logging
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from requests.exceptions import InvalidURL
from yt_dlp.downloader import external
from yt_dlp.networking.exceptions import RequestError
from yt_dlp.utils import DownloadError

from moodle_dl.config import view_logging_option
from moodle_dl.core.login import check_password, check_token
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import sync as run_sync
from moodle_dl.downloader.guarded_clients import GuardedYoutubeDL
from moodle_dl.failures import (
    DownloadFailureKind,
    ExpiredLoginError,
    FileElsewhereError,
    LoginFailureKind,
    MovedMoodleError,
    RunFailureKind,
    UnencryptedFileError,
    UnencryptedMoodleError,
    classify_failed_download,
    classify_failed_login,
    classify_failed_run,
)
from moodle_dl.moodle.cookie_file import keep_cookies_encrypted
from moodle_dl.moodle.login_guard import TokenGuard, check_that_login_may_go_to
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.page_guard import MoodlePageGuard
from moodle_dl.moodle.request_helper import RequestHelper
from tests.conftest import load_configured
from tests.fake_moodle import SESSION_COOKIE, TOKEN, resource_module, section
from tests.moved_moodle import RawRedirect, Website, many_names, parse

HTTP, HTTPS = 'http://moodle.uni.example:{http_port}', 'https://moodle.uni.example:{https_port}'
REFUSED = {
    'subdomain': (HTTP, 'http://learn.uni.example:{http_port}', MovedMoodleError),
    'foreign': (HTTPS, 'https://evil.example:{https_port}', MovedMoodleError),
    'another port': (HTTP, HTTPS, MovedMoodleError),
    'to http': (HTTPS, HTTP, UnencryptedMoodleError),
    'to http, foreign': (HTTPS, 'http://evil.example:{http_port}', MovedMoodleError),
}
HARMLESS = {
    'www is added': (HTTP, 'http://www.moodle.uni.example:{http_port}'),
    'www is removed': ('https://www.moodle.uni.example:{https_port}', HTTPS),
}
CONTENT = b'%PDF-1.4 notes'
STATUSES = [301, 302, 303, 307, 308]


@pytest.fixture
def names(monkeypatch):
    with many_names(monkeypatch) as names:
        yield names


def call_like_a_scan(session, site):
    async def call():
        client = RequestHelper(session.config, session.opts, site, TOKEN)
        async with client.connections:
            return await client.async_post('core_enrol_get_users_courses')

    return asyncio.run(call())


CLIENTS = {
    'first call of a run': lambda session, site: RequestHelper(session.config, session.opts, site, TOKEN).post(
        'core_enrol_get_users_courses'
    ),
    'later calls of a run': call_like_a_scan,
    'login with a token': lambda session, site: check_token(session, site, TOKEN),
    'login with a password': lambda session, site: check_password(session, site, 'student', 'correct horse'),
}


@pytest.fixture
def lead(names, workdir):
    def lead(old, new, status):
        old, new = names.address(old), names.address(new)
        names.status = status
        names.target_of = {old: new}
        site = names.add_moodle(new)
        config, opts = load_configured(workdir, site)
        opts.skip_cert_verify = True
        return Session(opts, config), parse(old), new

    return lead


@pytest.mark.parametrize('status', STATUSES)
@pytest.mark.parametrize('case', REFUSED)
@pytest.mark.parametrize('client', CLIENTS)
def test_nothing_is_sent_to_another_server(names, lead, caplog, client, case, status):
    caplog.set_level(logging.DEBUG)
    old, new, error_type = REFUSED[case]
    session, site, new = lead(old, new, status)

    with pytest.raises(error_type) as error:
        CLIENTS[client](session, site)

    assert names.received_at(new) == []
    # It is not tried again.
    assert len(names.received) == 1
    assert '.php' not in str(error.value)
    assert (new.partition('://')[2] in str(error.value)) is (error_type is MovedMoodleError)
    assert TOKEN not in str(error.value) + caplog.text


@pytest.mark.parametrize('status', [301, 302, 307, 308])
@pytest.mark.parametrize('case', HARMLESS)
@pytest.mark.parametrize('client', CLIENTS)
def test_harmless_redirects_go_on(names, lead, client, case, status):
    session, site, new = lead(*HARMLESS[case], status)

    CLIENTS[client](session, site)

    # With its whole content, also where the clients would send a GET without it
    before, after = (names.received_at(address) for address in (names.address(HARMLESS[case][0]), new))
    assert after[0].splitlines()[-1] == before[0].splitlines()[-1] != ''


@pytest.fixture
def raw_redirect():
    server = RawRedirect()
    yield server
    server.close()


def download_with_yt_dlp(session, site):
    guard = MoodlePageGuard(site, token_guard=TokenGuard(TOKEN, [site]))
    with GuardedYoutubeDL({'quiet': True, 'cachedir': False, 'proxy': ''}, guard) as client:
        client.urlopen(f'{site.url_base}webservice/pluginfile.php/1/a/b/c?token={TOKEN}')


@pytest.mark.parametrize('status', STATUSES)
@pytest.mark.parametrize('order', ['known host first', 'other host first'])
@pytest.mark.parametrize('client', [*CLIENTS, 'yt-dlp'])
def test_a_backslash_leads_nowhere(names, raw_redirect, workdir, monkeypatch, client, order, status):
    "requests reads such an address in one way before a redirect and in another way when it follows it."
    monkeypatch.setattr(RequestHelper, 'MAX_RETRIES', 1)
    port = raw_redirect.port
    hosts = [f'moodle.uni.example:{port}', f'evil.example:{port}']
    first, second = hosts if order == 'known host first' else reversed(hosts)
    raw_redirect.status = status
    raw_redirect.location = f'http://{first}\\@{second}/x?token={TOKEN}'.encode()
    site = parse(f'http://moodle.uni.example:{port}')
    config, opts = load_configured(workdir, names.add_moodle(site.url_base.rstrip('/')))
    call = download_with_yt_dlp if client == 'yt-dlp' else CLIENTS[client]

    with pytest.raises((ConnectionError, RequestError)) as error:
        call(Session(opts, config), site)

    assert len(raw_redirect.received) == 1
    assert TOKEN not in str(error.value)


@pytest.mark.parametrize(
    ('known', 'target', 'error'),
    [
        ('http://m.example', 'https://m.example/x', None),
        ('http://m.example', 'https://www.m.example/x', None),
        ('http://m.example', 'http://m.example/x', None),
        ('https://M.example', 'https://m.example:443/x', None),
        ('https://m.example:8443', 'https://m.example:8443/x', None),
        ('https://m.example:8443', 'https://m.example/x', MovedMoodleError),
        ('https://m.example:8443', 'https://www.m.example/x', MovedMoodleError),
        ('http://m.example:8080', 'http://m.example/x', MovedMoodleError),
        ('http://m.example:8080', 'https://m.example/x', MovedMoodleError),
        ('https://m.example', 'https://m.example:8443/x', MovedMoodleError),
        ('https://m.example', 'https://www.www.m.example/x', MovedMoodleError),
        ('https://m.example', 'https://m.example.evil.example/x', MovedMoodleError),
        ('https://m.example', 'https://m.example@evil.example/x', MovedMoodleError),
        ('https://m.example', 'https://m.example:443@evil.example/x', MovedMoodleError),
        ('https://m.example', 'https://evil.example#@m.example/x', MovedMoodleError),
        ('https://m.example', 'https://evil.example\\@m.example/x', InvalidURL),
        ('https://m.example', 'https://m.example\\@evil.example/x', InvalidURL),
        ('https://m.example', 'https:\\\\m.example/x', InvalidURL),
        ('https://m.example', 'https://m.example/a\\b', None),
        ('https://m\u00f6.example', 'https://m\u00f6.example/x', None),
        ('https://m.example', 'https://m\u0455.example/x', MovedMoodleError),
        ('https://m.example', 'http://m.example/x', UnencryptedMoodleError),
        ('https://m.example', 'https://[bad/x', InvalidURL),
        ('https://m.example', 'https://m.example:99999/x', InvalidURL),
        ('https://m.example', '', InvalidURL),
    ],
)
def test_the_known_address_decides(known, target, error):
    if error is None:
        check_that_login_may_go_to(target, parse(known))
        return
    with pytest.raises(error):
        check_that_login_may_go_to(target, parse(known))


def test_the_name_of_the_new_server_can_not_look_like_another_one():
    with pytest.raises(MovedMoodleError) as error:
        check_that_login_may_go_to('https://user:geheim@m\u0455.example/secret?key=1', parse('https://m.example'))

    assert error.value.host == 'xn--m-dvb.example'
    assert all(text not in str(error.value) for text in ('secret', 'geheim', 'key'))


@pytest.mark.parametrize('token', [TOKEN, f'%{ord(TOKEN[0]):x}{TOKEN[1:]}'], ids=['plain', 'encoded'])
def test_a_download_leads_the_token_nowhere_else(token):
    guard = TokenGuard(TOKEN, [parse('https://m.example')])

    guard.check('https://storage.example/signed?key=1')
    guard.check(f'https://m.example/file?token={token}')
    with pytest.raises(FileElsewhereError):
        guard.check(f'https://evil.example/?token={token}')
    with pytest.raises(UnencryptedFileError):
        guard.check(f'http://m.example/file?token={token}')


def test_a_token_in_an_address_inside_an_address_is_found():
    guard = TokenGuard('ab-cd', [parse('https://m.example')])
    encoded_three_times = 'ab%25252Dcd'

    with pytest.raises(FileElsewhereError):
        guard.check(f'https://evil.example/login?back={encoded_three_times}')
    TokenGuard('', [parse('https://m.example')]).check('https://evil.example/')


@pytest.mark.parametrize(
    ('error', 'run', 'login'),
    [
        (MovedMoodleError('m.example'), RunFailureKind.MOVED, LoginFailureKind.MOVED),
        (MovedMoodleError('m.example', is_temporary=True), RunFailureKind.MOVED_FOR_NOW, LoginFailureKind.MOVED),
        (UnencryptedMoodleError('http://m.example/'), RunFailureKind.UNENCRYPTED, LoginFailureKind.UNENCRYPTED),
    ],
)
def test_front_ends_can_tell_both_apart(error, run, login):
    assert (classify_failed_run(error), classify_failed_login(error)) == (run, login)


# --- Files ---


@pytest.fixture
def session_with_a_file(names, workdir):
    old, new = names.address(HTTP), names.address('http://learn.uni.example:{http_port}')
    site, other = names.add_moodle(old), names.add_moodle(new)
    path = '11/mod_resource/content/1/notes.pdf'
    address = site.add_file(path, CONTENT)
    other.add_file(path, CONTENT)
    site.add_course(101, 'Algebra', [section(11, 'W', [resource_module(501, 'N', address, 'notes.pdf', 14, 1)])])
    names.target_of = {old: new}
    names.is_led = lambda path: 'pluginfile' in path
    config, opts = load_configured(workdir, site)
    return Session(opts, config)


@pytest.mark.parametrize('status', STATUSES)
def test_a_file_that_moves_with_its_whole_address_takes_no_token_along(names, session_with_a_file, workdir, status):
    names.status = status

    failed = run_sync(session_with_a_file, RunControl(), [])

    host = names.address('learn.uni.example:{http_port}')
    assert [str(task.status.error) for task in failed] == [f'The file leads to {host}. Nothing was sent there.']
    assert {address for address, _ in names.received} == {names.address(HTTP)}
    names.target_of = {}
    assert run_sync(session_with_a_file, RunControl(), []) == []
    assert [path.read_bytes() for path in workdir.rglob('*.pdf')] == [CONTENT]


def test_a_page_with_the_token_takes_it_nowhere_else(names, session_with_a_file):
    (site,) = [site for address, site in names.site_of.items() if address == names.address(HTTP)]
    module = site.course_contents[101][0]['modules'][0]
    module['modname'] = 'moodecvideo'

    failed = run_sync(session_with_a_file, RunControl(), [])

    assert [type(task.status.error) for task in failed] == [FileElsewhereError]
    assert {address for address, _ in names.received} == {names.address(HTTP)}


def test_a_moodle_that_moves_during_the_download_ends_the_run(names, session_with_a_file):
    is_moved = threading.Event()

    def is_led(path):
        if 'pluginfile' in path:
            is_moved.set()
        return is_moved.is_set()

    names.is_led = is_led

    with pytest.raises(MovedMoodleError, match='learn.uni.example'):
        run_sync(session_with_a_file, RunControl(), [])

    assert {address for address, _ in names.received} == {names.address(HTTP)}


def test_an_expired_login_does_not_explain_a_file_that_leads_elsewhere(names, session_with_a_file):
    site = names.site_of[names.address(HTTP)]
    other = site.add_file('12/mod_resource/content/1/other.pdf', CONTENT)
    site.course_contents[101][0]['modules'].append(resource_module(502, 'O', other, 'other.pdf', 14, 1))
    names.is_led = lambda path: path.endswith('notes.pdf')
    site.expires_before = 'other.pdf'
    messages = []
    service = SimpleNamespace(
        notify_about_changes_in_moodle=lambda *_: None,
        notify_about_failed_downloads=lambda tasks: messages.extend(type(task.status.error) for task in tasks),
        notify_about_error=lambda *_: None,
    )

    with pytest.raises(ExpiredLoginError):
        run_sync(session_with_a_file, RunControl(), [service])

    assert messages == [FileElsewhereError]


def test_a_moodle_that_lists_its_files_under_another_name_still_works(names, session_with_a_file, workdir):
    "Behind a proxy, a Moodle can have several names."
    names.is_led = lambda _path: False
    old, new = names.address(HTTP), names.address('http://learn.uni.example:{http_port}')
    contents = names.site_of[old].course_contents[101][0]['modules'][0]['contents'][0]
    contents['fileurl'] = contents['fileurl'].replace(old, new)

    assert run_sync(session_with_a_file, RunControl(), []) == []

    assert [path.read_bytes() for path in workdir.rglob('*.pdf')] == [CONTENT]


def list_a_file(names, address_of_moodle, address_of_file, **options):
    "The Moodle has one file, and lists it at another address than its own."
    site, other = names.add_moodle(address_of_moodle), names.site_of.get(address_of_file)
    other = other or names.add_moodle(address_of_file)
    path = '11/mod_resource/content/1/notes.pdf'
    module = resource_module(501, 'N', other.add_file(path, CONTENT), 'notes.pdf', len(CONTENT), 1)
    site.files[f'/webservice/pluginfile.php/{path}'] = other.files[f'/webservice/pluginfile.php/{path}']
    site.add_course(101, 'Algebra', [section(11, 'W', [module | options])])
    return site


def open_session(workdir, site, **options):
    config, opts = load_configured(workdir, site, use_http=site.base_url.startswith('http://'), **options)
    opts.skip_cert_verify = True
    return Session(opts, config)


@pytest.mark.parametrize('listed', [HTTP, 'http://www.moodle.uni.example:{http_port}'])
def test_a_file_that_is_listed_without_encryption_is_asked_for_with_it(names, workdir, listed):
    listed = names.address(listed)
    session = open_session(workdir, list_a_file(names, names.address(HTTPS), listed))

    assert run_sync(session, RunControl(), []) == []

    assert names.received_at(listed) == []
    assert [path.read_bytes() for path in workdir.rglob('*.pdf')] == [CONTENT]


@pytest.mark.parametrize('modname', ['resource', 'moodecvideo'])
def test_a_file_at_another_server_without_encryption_costs_only_itself(names, workdir, modname):
    other = names.address('http://files.uni.example:{http_port}')
    site = list_a_file(names, names.address(HTTPS), other, modname=modname)
    good = site.add_file('12/mod_resource/content/1/good.pdf', CONTENT)
    site.course_contents[101][0]['modules'].append(resource_module(502, 'G', good, 'good.pdf', len(CONTENT), 1))
    session = open_session(workdir, site)

    # The next run tries it again.
    for _run in range(2):
        failed = run_sync(session, RunControl(), [])

        assert [classify_failed_download(task.status.error).kind for task in failed] == [
            DownloadFailureKind.UNENCRYPTED
        ]
        assert 'files.uni.example' in str(failed[0].status.error)
    assert names.received_at(other) == []
    assert [path.name for path in workdir.rglob('*.pdf')] == ['good.pdf']


def test_a_link_without_a_secret_may_have_no_encryption(names, workdir):
    other = names.address('http://files.uni.example:{http_port}')
    site = names.add_moodle(names.address(HTTPS))
    names.site_of[other] = Website(**{'x.pdf': (CONTENT, 'application/pdf')})
    link = {'type': 'url', 'filename': 'L', 'fileurl': f'{other}/x.pdf', 'filesize': 0, 'timemodified': 1}
    site.add_course(101, 'A', [section(11, 'W', [{'id': 501, 'name': 'L', 'modname': 'url', 'contents': [link]}])])

    assert run_sync(open_session(workdir, site, download_linked_files=True), RunControl(), []) == []

    assert [path.read_bytes() for path in workdir.rglob('*.pdf')] == [CONTENT]


# --- Videos ---

VIDEO = b'\0\0\0\x18ftypmp42' + b'0' * 2000
PLAYLIST = '#EXTM3U\n#EXT-X-TARGETDURATION:5\n#EXTINF:5,\n{}/part.ts\n#EXT-X-ENDLIST\n'
PAGES = {
    'video tag': '<video src="{}/v.mp4"></video>',
    'player': '<script>flashvars = {{}}; file: "{}/v.mp4"</script>',
    'json': '<script type="application/ld+json">{{"@context": "https://schema.org", "@type": "VideoObject",'
    ' "name": "n", "contentUrl": "{}/v.mp4"}}</script>',
    'open graph': '<meta property="og:video" content="{}/v.mp4">',
    'live stream': '<video src="{}/live.m3u8"></video>',
}


@pytest.fixture
def ffmpeg_arguments(monkeypatch):
    "What yt-dlp would start ffmpeg with. Every user of the computer could see it."
    arguments = []

    class Popen:
        def __init__(self, args, **_):
            arguments.append(args)
            Path(args[-1].removeprefix('file:')).write_bytes(VIDEO)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def wait(self):
            return 0

    monkeypatch.setattr(external, 'Popen', Popen)
    ffmpeg = {'available': True, 'executable': 'ffmpeg', 'basename': 'ffmpeg', '_features': {}}
    for name, value in (ffmpeg | {'check_version': lambda _self: None}).items():
        monkeypatch.setattr(external.FFmpegPostProcessor, name, value, raising=False)
    return arguments


@pytest.mark.parametrize('page', PAGES)
def test_a_video_of_another_server_does_not_learn_the_token(names, workdir, ffmpeg_arguments, page):
    site, video_server = names.add_moodle(names.address(HTTP)), names.address('http://video.example:{http_port}')
    playlist = PLAYLIST.format(video_server).encode(), 'application/vnd.apple.mpegurl'
    names.site_of[video_server] = Website(**{'v.mp4': (VIDEO, 'video/mp4'), 'live.m3u8': playlist})
    content = f'<html><head><title>Lesson</title></head><body>{PAGES[page].format(video_server)}</body></html>'
    address = site.add_file('11/mod_moodecvideo/content/1/index.html', content.encode(), 'text/html')
    module = resource_module(501, 'V', address, 'index.html', len(content), 1) | {'modname': 'moodecvideo'}
    site.add_course(101, 'A', [section(11, 'W', [module])])
    # yt-dlp loads a stream itself if it can.
    session = open_session(workdir, site, yt_dlp_options={'hls_prefer_native': False})

    run_sync(session, RunControl(), [])

    requests = names.received_at(video_server)
    assert requests
    assert TOKEN not in str(requests) + str(ffmpeg_arguments)
    assert bool(ffmpeg_arguments) is (page == 'live stream')
    # The rest of the address stays, because some servers want to know where the video is shown.
    assert 'Referer: ' + names.address(HTTP) in str(ffmpeg_arguments or requests)


@pytest.mark.parametrize('is_native', [True, False])
def test_ffmpeg_gets_no_address_with_the_token(names, workdir, ffmpeg_arguments, is_native):
    guard = MoodlePageGuard(parse('https://m.example'), token_guard=TokenGuard(TOKEN, [parse('https://m.example')]))
    info = {
        'id': 'x',
        'title': f'x?token={TOKEN}',
        'ext': 'mp4',
        'url': f'https://m.example/live.m3u8?token={TOKEN}',
        'webpage_url': f'https://m.example/page?token={TOKEN}',
        'protocol': 'm3u8_native' if is_native else 'm3u8',
        'extractor': 'x',
        'extractor_key': 'x',
    }
    params = {'quiet': True, 'cachedir': False, 'proxy': '', 'outtmpl': str(workdir / '%(id)s'), 'ignoreerrors': True}

    with GuardedYoutubeDL(params, guard) as client:
        with pytest.raises(DownloadError, match='without showing the token'):
            client.process_ie_result(info, download=True)

    assert ffmpeg_arguments == []


# --- Cookies ---


def test_the_autologin_key_goes_only_to_the_moodle(names, workdir, caplog):
    old, new = names.address(HTTP), names.address('http://evil.example:{http_port}')
    site, other = names.add_moodle(old), names.add_moodle(new)
    other.enable_web_login()
    site.ws['tool_mobile_get_autologin_key'] = other.ws['tool_mobile_get_autologin_key']
    config, opts = load_configured(workdir, site, download_also_with_cookie=True)

    run_sync(Session(opts, config), RunControl(), [])

    assert names.received_at(new) == []
    assert 'No Moodle cookies are fetched' in caplog.text


def test_cookies_are_not_tested_without_encryption(names, workdir):
    old, new = names.address(HTTPS), names.address(HTTP)
    site = names.add_moodle(old)
    names.target_of = {old: new}
    names.is_led = lambda path: path == '/user/preferences.php'
    config, opts = load_configured(workdir, site, use_http=False, download_also_with_cookie=True)
    opts.skip_cert_verify = True
    row = f'moodle.uni.example\tFALSE\t/\tFALSE\t0\tMoodleSession\t{SESSION_COOKIE}\n'
    (workdir / 'Cookies.txt').write_text('# Netscape HTTP Cookie File\n' + row, encoding='utf-8')

    run_sync(Session(opts, config), RunControl(), [])

    assert names.received_at(new) == []


def test_a_check_of_the_login_reports_a_move_too(names, lead):
    session, site, _new = lead(*REFUSED['subdomain'][:2], 308)
    session.config.set_moodle_URL(site)

    with pytest.raises(MovedMoodleError):
        MoodleService(session.config, session.opts).check_that_login_is_valid()


@pytest.mark.parametrize('domain', ['moodle.uni.example', '.uni.example', 'www.moodle.uni.example'])
@pytest.mark.parametrize('client', ['aiohttp', 'yt-dlp'])
def test_a_link_without_encryption_gets_no_cookies_of_a_moodle_that_has_it(names, workdir, client, domain):
    site, without_encryption = names.add_moodle(names.address(HTTPS)), names.address(HTTP)
    host = 'www.moodle' if domain.startswith('www') else 'moodle'
    without_encryption = without_encryption.replace('moodle', host, 1)
    # yt-dlp looks only at web pages.
    kind = 'application/pdf' if client == 'aiohttp' else 'text/html'
    names.site_of[without_encryption] = Website(**{'x.pdf': (CONTENT, kind)})
    address = f'{without_encryption}/x.pdf'
    link = {'type': 'url', 'filename': 'L', 'fileurl': address, 'filesize': 0, 'timemodified': 1}
    site.add_course(101, 'A', [section(11, 'W', [{'id': 501, 'name': 'L', 'modname': 'url', 'contents': [link]}])])
    session = open_session(workdir, site, download_linked_files=True)
    includes_subdomains = 'TRUE' if domain.startswith('.') else 'FALSE'
    row = f'{domain}\t{includes_subdomains}\t/\tFALSE\t0\tMoodleSession\t{SESSION_COOKIE}\n'
    text = '# Netscape HTTP Cookie File\n' + row
    (workdir / 'Cookies.txt').write_text(text, encoding='utf-8')

    run_sync(session, RunControl(), [])

    assert names.received_at(without_encryption)
    assert SESSION_COOKIE not in str(names.received_at(without_encryption))
    assert (workdir / 'Cookies.txt').read_text(encoding='utf-8') == text


def test_only_the_cookies_of_a_moodle_with_encryption_change():
    text = (
        '# Netscape HTTP Cookie File\n'
        '#HttpOnly_m.example\tFALSE\t/\tFALSE\t0\tMoodleSession\ta\r\n'
        'other.example\tFALSE\t/\tFALSE\t0\tMoodleSession\tb\n'
        'broken line\n'
    )

    assert keep_cookies_encrypted(text, parse('http://m.example')) == text
    assert keep_cookies_encrypted(text, parse('https://m.example')) == text.replace(
        'm.example\tFALSE\t/\tFALSE', 'm.example\tFALSE\t/\tTRUE', 1
    )


def test_a_page_that_needs_the_cookies_is_asked_for_with_encryption(names, workdir):
    site, without_encryption = names.add_moodle(names.address(HTTPS)), names.address(HTTP)
    site.enable_web_login()
    site.pages['/local/files/doc.html'] = 'The page'
    link = f'<a href="{names.address("http://moodle.uni.example:{https_port}")}/local/files/doc.html">x</a>'
    module = {'id': 501, 'name': 'Label', 'modname': 'label', 'description': link}
    site.add_course(101, 'A', [section(11, 'W', [module])])
    options = {'download_links_in_descriptions': True, 'download_also_with_cookie': True}

    assert run_sync(open_session(workdir, site, **options), RunControl(), []) == []

    assert any('doc.html' in request for request in site.requests)
    assert names.received_at(without_encryption) == []


def test_an_activity_at_another_server_without_encryption_keeps_its_only_try(names, workdir):
    other = names.address('http://tools.uni.example:{http_port}')
    site = names.add_moodle(names.address(HTTPS))
    site.enable_web_login()
    names.add_moodle(other)
    module = {'id': 501, 'name': 'Talk', 'modname': 'lti', 'url': f'{other}/mod/lti/view.php?id=501'}
    site.add_course(101, 'A', [section(11, 'W', [module])])
    session = open_session(workdir, site, **{view_logging_option('lti'): True})

    # A page that was opened once would not be tried in the next run.
    for _run in range(2):
        failed = run_sync(session, RunControl(), [])

        assert [type(task.status.error) for task in failed] == [UnencryptedFileError]
    assert names.received_at(other) == []
