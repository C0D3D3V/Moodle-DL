"""Token, password and autologin key never follow a redirect to another server, and the user learns where it leads."""

import asyncio
import logging

import pytest
from requests.exceptions import InvalidURL

from moodle_dl.core.login import check_password, check_token
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import sync as run_sync
from moodle_dl.failures import (
    LoginFailureKind,
    MovedMoodleError,
    RunFailureKind,
    UnencryptedMoodleError,
    classify_failed_login,
    classify_failed_run,
)
from moodle_dl.moodle.login_guard import TokenGuard, check_that_login_may_go_to
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestHelper
from tests.conftest import load_configured
from tests.fake_moodle import SESSION_COOKIE, TOKEN, resource_module, section
from tests.moved_moodle import many_names, parse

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


@pytest.mark.parametrize('status', [307, 308])
@pytest.mark.parametrize('case', HARMLESS)
@pytest.mark.parametrize('client', CLIENTS)
def test_harmless_redirects_go_on(names, lead, client, case, status):
    session, site, new = lead(*HARMLESS[case], status)

    CLIENTS[client](session, site)

    assert names.received_at(new)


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
        ('https://m.example', 'https://evil.example\\@m.example/x', MovedMoodleError),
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
    with pytest.raises(MovedMoodleError):
        guard.check(f'https://evil.example/?token={token}')


@pytest.mark.parametrize(
    ('error', 'run', 'login'),
    [
        (MovedMoodleError('m.example'), RunFailureKind.MOVED, LoginFailureKind.MOVED),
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

    with pytest.raises(MovedMoodleError, match='learn.uni.example'):
        run_sync(session_with_a_file, RunControl(), [])

    assert {address for address, _ in names.received} == {names.address(HTTP)}
    names.target_of = {}
    assert run_sync(session_with_a_file, RunControl(), []) == []
    assert [path.read_bytes() for path in workdir.rglob('*.pdf')] == [CONTENT]


def test_a_page_with_the_token_takes_it_nowhere_else(names, session_with_a_file):
    (site,) = [site for address, site in names.site_of.items() if address == names.address(HTTP)]
    module = site.course_contents[101][0]['modules'][0]
    module['modname'] = 'moodecvideo'

    with pytest.raises(MovedMoodleError):
        run_sync(session_with_a_file, RunControl(), [])

    assert {address for address, _ in names.received} == {names.address(HTTP)}


def test_a_moodle_that_lists_its_files_under_another_name_still_works(names, session_with_a_file, workdir):
    "Behind a proxy, a Moodle can have several names."
    names.is_led = lambda _path: False
    old, new = names.address(HTTP), names.address('http://learn.uni.example:{http_port}')
    contents = names.site_of[old].course_contents[101][0]['modules'][0]['contents'][0]
    contents['fileurl'] = contents['fileurl'].replace(old, new)

    assert run_sync(session_with_a_file, RunControl(), []) == []

    assert [path.read_bytes() for path in workdir.rglob('*.pdf')] == [CONTENT]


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
