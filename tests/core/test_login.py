"""What a login and a logout change on this computer: the login in config.json and the cookies of the Moodle."""

import json
import logging

import pytest
import requests

from moodle_dl.core.login import RefusedTokenError, log_in_with_password, log_out, save_login
from moodle_dl.core.session import Session
from moodle_dl.moodle.request_helper import RequestRejectedError
from tests.conftest import load_configured, make_opts, write_config
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN, moodle_error

OTHER_TOKEN = '0f' * 16
OTHER_USER = 8
VERSION = 2024100700
HEADER = '# Netscape HTTP Cookie File\n'


def cookie(domain: str, value: str = 'x') -> str:
    return f'{domain}\tFALSE\t/\tFALSE\t0\tMoodleSession\t{value}\n'


OTHER_COOKIES = '# My own\n' + cookie('.videos.example') + cookie('files.127.0.0.1') + '#HttpOnly_' + cookie('7.0.0.1')
COOKIES_OF_THE_MOODLE = cookie('127.0.0.1') + '#HttpOnly_' + cookie('127.0.0.1')


@pytest.fixture
def cookies(workdir):
    path = workdir / 'Cookies.txt'
    path.write_text(HEADER + COOKIES_OF_THE_MOODLE + OTHER_COOKIES, encoding='utf-8')
    return path


@pytest.fixture
def session(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle, userid=7, version=VERSION)
    return Session(opts, config)


@pytest.fixture
def log_in_as_somebody_else(session, fake_moodle):
    def log_in(private_token=None):
        fake_moodle.accepted_tokens = {OTHER_TOKEN}
        fake_moodle.user_id = OTHER_USER
        save_login(session, session.config.get_moodle_URL(), OTHER_TOKEN, private_token)

    return log_in


def saved(workdir) -> dict:
    return json.loads((workdir / 'config.json').read_text(encoding='utf-8'))


# --- What a login saves ---


def test_a_login_as_somebody_else_leaves_nothing_of_the_one_before(workdir, log_in_as_somebody_else):
    before = saved(workdir)

    log_in_as_somebody_else()

    del before['privatetoken']
    assert saved(workdir) == before | {'token': OTHER_TOKEN, 'userid': OTHER_USER, 'version': VERSION}


def test_the_private_token_stays_with_the_same_token(session, workdir):
    save_login(session, session.config.get_moodle_URL(), TOKEN)

    assert saved(workdir)['privatetoken'] == PRIVATE_TOKEN


@pytest.mark.parametrize('code', ['invalidtoken', 'accessexception'])
def test_a_refused_token_is_not_saved_nor_shown(session, workdir, fake_moodle, cookies, caplog, code):
    caplog.set_level(logging.DEBUG)
    before = (workdir / 'config.json').read_bytes(), cookies.read_bytes()
    fake_moodle.accepted_tokens.add(OTHER_TOKEN)
    fake_moodle.ws['core_webservice_get_site_info'] = moodle_error(code, 'Invalid token')

    with pytest.raises(RefusedTokenError) as error:
        save_login(session, session.config.get_moodle_URL(), OTHER_TOKEN)

    assert ((workdir / 'config.json').read_bytes(), cookies.read_bytes()) == before
    assert OTHER_TOKEN not in str(error.value) + caplog.text


@pytest.mark.parametrize('answer', [[], {}, {'userid': 7, 'version': 'x'}, {'userid': 7, 'version': None}], ids=str)
def test_an_answer_that_names_no_account_is_no_login(session, workdir, fake_moodle, answer):
    before = saved(workdir)
    fake_moodle.ws['core_webservice_get_site_info'] = answer

    with pytest.raises(RuntimeError):
        save_login(session, session.config.get_moodle_URL(), TOKEN)

    assert saved(workdir) == before


def test_an_account_that_was_written_by_hand_helps_if_the_moodle_can_not_tell_it(session, workdir, fake_moodle):
    fake_moodle.accepted_tokens = {OTHER_TOKEN}
    fake_moodle.ws['core_webservice_get_site_info'] = moodle_error('codingerror', 'Broken')

    save_login(session, session.config.get_moodle_URL(), OTHER_TOKEN)

    assert (saved(workdir)['token'], saved(workdir)['userid']) == (OTHER_TOKEN, 7)


@pytest.mark.parametrize(('code', 'has_account'), [('codingerror', False), ('sitepolicynotagreed', True)])
def test_other_errors_of_the_moodle_end_the_login(session, workdir, fake_moodle, code, has_account):
    if not has_account:
        session.config.remove_property('userid')
    before = saved(workdir)
    fake_moodle.ws['core_webservice_get_site_info'] = moodle_error(code, 'No')

    with pytest.raises(RequestRejectedError):
        save_login(session, session.config.get_moodle_URL(), TOKEN)

    assert saved(workdir) == before


def test_the_token_is_not_led_from_https_to_http(session, workdir, https_moodle, fake_moodle, monkeypatch):
    session.opts.skip_cert_verify = True
    page = '/webservice/rest/server.php'
    handle = https_moodle._handle_ws

    def lead_to_http(request):
        response = handle(request)
        response.status_code = 307
        response.headers['Location'] = fake_moodle.base_url.rstrip('/') + page
        return response

    monkeypatch.setattr(https_moodle, '_handle_ws', lead_to_http)
    site = session.config.get_moodle_URL()
    site.use_http = False
    site.domain = https_moodle.domain
    site.__post_init__()

    with pytest.raises((ValueError, requests.RequestException), match='without encryption'):
        save_login(session, site, TOKEN)

    assert fake_moodle.requests == []


# --- Cookies ---


def test_a_login_as_somebody_else_removes_only_the_cookies_of_the_moodle(cookies, log_in_as_somebody_else):
    log_in_as_somebody_else()

    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES


def test_without_other_cookies_the_file_goes(cookies, log_in_as_somebody_else):
    cookies.write_text(HEADER + COOKIES_OF_THE_MOODLE, encoding='utf-8')

    log_in_as_somebody_else()

    assert not cookies.exists()


def test_cookies_of_a_host_without_a_dot_go_too(session, cookies):
    "Python adds .local to its name in the file, a browser does not."
    session.config.set_property('moodle_domain', 'moodle:8080')
    mine = cookie('moodle.local') + cookie('moodle')
    cookies.write_text(HEADER + mine + cookie('other.local'), encoding='utf-8')

    log_out(session)

    assert cookies.read_text(encoding='utf-8') == HEADER + cookie('other.local')


def test_a_new_login_of_the_same_account_keeps_all_cookies(session, cookies, fake_moodle):
    before = cookies.read_bytes()
    fake_moodle.accepted_tokens = {OTHER_TOKEN}

    save_login(session, session.config.get_moodle_URL(), OTHER_TOKEN)

    assert cookies.read_bytes() == before


def test_if_nobody_knows_whose_the_old_login_is_its_cookies_go(session, cookies, fake_moodle):
    session.config.remove_property('userid')
    fake_moodle.accepted_tokens = {OTHER_TOKEN}

    save_login(session, session.config.get_moodle_URL(), OTHER_TOKEN)

    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES


def test_the_same_token_is_the_same_account(session, cookies):
    session.config.remove_property('userid')
    before = cookies.read_bytes()

    save_login(session, session.config.get_moodle_URL(), TOKEN)

    assert cookies.read_bytes() == before


def test_a_new_configuration_in_an_old_folder_removes_the_cookies(workdir, fake_moodle, cookies):
    from moodle_dl.config import ConfigHelper
    from moodle_dl.core.site_check import check_site

    write_config(workdir, fake_moodle)
    opts = make_opts(workdir)
    # As --init does, which does not read the old file.
    new_session = Session(opts, ConfigHelper(opts))

    save_login(new_session, check_site(new_session, fake_moodle.base_url, allow_http=True).site, TOKEN)

    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES


def test_cookies_go_only_after_the_new_login_was_saved(session, cookies, log_in_as_somebody_else, monkeypatch):
    before = cookies.read_bytes()

    def fail(*_):
        raise OSError('disk full')

    monkeypatch.setattr(session.config, '_write', fail)
    with pytest.raises(OSError, match='disk full'):
        log_in_as_somebody_else()

    assert cookies.read_bytes() == before


def test_cookies_that_can_not_be_removed_are_reported(cookies, workdir, log_in_as_somebody_else, monkeypatch, caplog):
    def fail(*_):
        raise PermissionError('locked')

    monkeypatch.setattr('moodle_dl.moodle.cookie_handler.replace_private_file', fail)

    log_in_as_somebody_else()

    assert saved(workdir)['token'] == OTHER_TOKEN
    assert 'The cookies of the login before could not be removed: locked' in caplog.text


# --- Logout ---


def other_files(workdir) -> dict:
    names = {'config.json', 'Cookies.txt'}
    return {path: path.read_bytes() for path in workdir.rglob('*') if path.is_file() and path.name not in names}


def test_a_logout_removes_the_login_and_the_cookies_and_nothing_else(session, workdir, cookies):
    (workdir / 'moodle_state.db').write_bytes(b'state')
    (workdir / 'Algebra').mkdir()
    (workdir / 'Algebra' / 'script.pdf').write_bytes(b'%PDF')
    settings, files = saved(workdir), other_files(workdir)

    was_logged_in = log_out(session)

    assert was_logged_in
    assert saved(workdir) == {
        name: value for name, value in settings.items() if name not in ('token', 'privatetoken', 'userid', 'version')
    }
    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES
    assert other_files(workdir) == files


def test_a_second_logout_changes_nothing(session, workdir):
    log_out(session)
    before = (workdir / 'config.json').read_bytes()

    assert not log_out(session)
    assert (workdir / 'config.json').read_bytes() == before


def test_the_moodle_does_not_hear_of_a_logout(session, fake_moodle):
    log_out(session)

    assert fake_moodle.requests == []


@pytest.mark.parametrize(
    'place', ['moodle_dl.moodle.cookie_handler.replace_private_file', 'moodle_dl.config.replace_private_file']
)
def test_a_logout_that_fails_leaves_the_login(session, workdir, cookies, monkeypatch, place):
    before = saved(workdir)

    def fail(*_):
        raise PermissionError('locked')

    monkeypatch.setattr(place, fail)
    with pytest.raises(PermissionError):
        log_out(session)

    assert saved(workdir) == before
    assert session.config.get_token() == TOKEN


def test_an_odd_cookie_file_does_not_stop_a_logout(session, cookies):
    cookies.write_bytes(b'\xef\xbb\xbf' + HEADER.encode() + b'\xff\xfe odd\n' + COOKIES_OF_THE_MOODLE.encode())

    log_out(session)

    assert cookies.read_bytes() == b'\xef\xbb\xbf' + HEADER.encode() + b'\xff\xfe odd\n'


def test_a_password_login_saves_the_account(session, workdir):
    session.config.remove_property('userid')

    log_in_with_password(session, session.config.get_moodle_URL(), 'student', 'correct horse')

    assert (saved(workdir)['userid'], saved(workdir)['version']) == (7, VERSION)
