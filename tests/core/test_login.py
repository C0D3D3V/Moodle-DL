"""What a login and a logout change on this computer: the login in config.json and the cookies of the Moodle."""

import contextlib
import json
import logging
from dataclasses import replace

import pytest

from moodle_dl.config import ConfigHelper
from moodle_dl.config_file import ConfigFile
from moodle_dl.core.login import (
    CheckedLogin,
    OldCookiesError,
    RefusedTokenError,
    check_token,
    is_of_another_account,
    log_out,
    save_checked_login,
)
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import parse_address
from moodle_dl.moodle.cookie_handler import CookieHandler
from moodle_dl.moodle.core_handler import Account, CoreHandler
from moodle_dl.moodle.login_guard import UnencryptedMoodleError
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError
from tests.conftest import load_configured, make_opts, write_config
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN, moodle_error
from tests.logins import log_in_with_password, log_in_with_token

OTHER_TOKEN = '0f' * 16
OTHER_USER = 8
VERSION = 2024100700
HEADER = '# Netscape HTTP Cookie File\n'


def cookie(domain: str, path: str = '/', includes_subdomains: str = 'FALSE', is_secure: str = 'FALSE') -> str:
    return f'{domain}\t{includes_subdomains}\t{path}\t{is_secure}\t0\tMoodleSession\tx\n'


OTHER_COOKIES = '# My own\n' + cookie('.videos.example') + cookie('files.127.0.0.1') + '#HttpOnly_' + cookie('0.0.1')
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
        fake_moodle.accepted_tokens.add(OTHER_TOKEN)
        fake_moodle.user_id = OTHER_USER
        log_in_with_token(session, session.config.get_moodle_URL(), OTHER_TOKEN, private_token)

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
    log_in_with_token(session, session.config.get_moodle_URL(), TOKEN)

    assert saved(workdir)['privatetoken'] == PRIVATE_TOKEN


@pytest.mark.parametrize('code', ['invalidtoken', 'accessexception'])
def test_a_refused_token_is_not_saved_nor_shown(session, workdir, fake_moodle, cookies, caplog, code):
    caplog.set_level(logging.DEBUG)
    before = (workdir / 'config.json').read_bytes(), cookies.read_bytes()
    fake_moodle.accepted_tokens.add(OTHER_TOKEN)
    fake_moodle.ws['core_webservice_get_site_info'] = moodle_error(code, 'Invalid token')

    with pytest.raises(RefusedTokenError) as error:
        log_in_with_token(session, session.config.get_moodle_URL(), OTHER_TOKEN)

    assert ((workdir / 'config.json').read_bytes(), cookies.read_bytes()) == before
    assert OTHER_TOKEN not in str(error.value) + caplog.text


@pytest.mark.parametrize(
    'answer',
    [
        [],
        {},
        {'userid': 7, 'version': 'x'},
        {'userid': 7, 'version': None},
        *({'userid': user_id, 'version': '2024100700'} for user_id in (None, {'a': 1}, '<x>', 0, -1, True, [1])),
    ],
    ids=str,
)
def test_an_answer_that_names_no_account_is_no_login(session, workdir, fake_moodle, answer):
    before = saved(workdir)
    fake_moodle.ws['core_webservice_get_site_info'] = answer

    with pytest.raises(RuntimeError):
        log_in_with_token(session, session.config.get_moodle_URL(), TOKEN)

    assert saved(workdir) == before


def test_an_account_that_was_written_by_hand_helps_if_the_moodle_can_not_tell_it(session, workdir, fake_moodle):
    fake_moodle.accepted_tokens = {OTHER_TOKEN}
    fake_moodle.ws['core_webservice_get_site_info'] = moodle_error('codingerror', 'Broken')

    log_in_with_token(session, session.config.get_moodle_URL(), OTHER_TOKEN)

    assert (saved(workdir)['token'], saved(workdir)['userid']) == (OTHER_TOKEN, 7)


def test_an_error_of_the_moodle_is_not_hidden_by_a_missing_address(session, fake_moodle):
    site = session.config.get_moodle_URL()
    session.config.remove_property('moodle_domain')
    fake_moodle.ws['core_webservice_get_site_info'] = moodle_error('codingerror', 'Broken')

    with pytest.raises(RequestRejectedError, match='codingerror'):
        log_in_with_token(session, site, TOKEN)


@pytest.mark.parametrize(('code', 'has_account'), [('codingerror', False), ('sitepolicynotagreed', True)])
def test_other_errors_of_the_moodle_end_the_login(session, workdir, fake_moodle, code, has_account):
    if not has_account:
        session.config.remove_property('userid')
    before = saved(workdir)
    fake_moodle.ws['core_webservice_get_site_info'] = moodle_error(code, 'No')

    with pytest.raises(RequestRejectedError):
        log_in_with_token(session, session.config.get_moodle_URL(), TOKEN)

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

    with pytest.raises(UnencryptedMoodleError):
        log_in_with_token(session, site, TOKEN)

    assert fake_moodle.requests == []


# --- Cookies ---


def test_a_login_as_somebody_else_removes_only_the_cookies_of_the_moodle(cookies, log_in_as_somebody_else):
    log_in_as_somebody_else()

    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES


# The address of the Moodle, a line of the file, and whether a browser sends the cookie there
COOKIES = {
    'folder of the moodle': ('https://uni.example/moodle/', cookie('uni.example', '/moodle/'), True),
    'folder without a slash': ('https://uni.example/moodle/', cookie('uni.example', '/moodle'), True),
    'page of the moodle': ('https://uni.example/moodle/', cookie('uni.example', '/moodle/mod/'), True),
    'folder above': ('https://uni.example/moodle/', cookie('uni.example', '/'), True),
    'another folder': ('https://uni.example/moodle/', cookie('uni.example', '/portal/'), False),
    'folder with the same beginning': ('https://uni.example/moodle/', cookie('uni.example', '/moodle2/'), False),
    'host above, for all': ('https://moodle.uni.example/', cookie('.uni.example', '/', 'TRUE'), True),
    'host above, only for itself': ('https://moodle.uni.example/', cookie('uni.example'), False),
    'host below': ('https://uni.example/', cookie('.moodle.uni.example', '/', 'TRUE'), False),
    'host with the same end': ('https://uni.example/', cookie('myuni.example'), False),
    'only over https': ('https://uni.example/', cookie('uni.example', is_secure='TRUE'), True),
    'only over https, but it has none': ('http://uni.example/', cookie('uni.example', is_secure='TRUE'), False),
    'capital letters': ('https://Uni.example/', cookie('UNI.example'), True),
    'special port': ('https://uni.example:8443/', cookie('uni.example'), True),
    # As Python writes them into the file
    'host without a dot': ('https://moodle:8080/', cookie('moodle.local'), True),
    'host without a dot from a browser': ('https://moodle/', cookie('moodle'), True),
    'another host without a dot': ('https://moodle/', cookie('other.local'), False),
    'letters outside of ascii': ('https://m\u00fcnchen.example/', cookie('xn--mnchen-3ya.example'), True),
    'ip v6': ('https://[::1]/', cookie('[::1].local'), True),
    'line with a missing field': ('https://uni.example/', 'uni.example\tFALSE\t/\n', False),
}


@pytest.mark.parametrize(('address', 'line', 'is_removed'), COOKIES.values(), ids=COOKIES)
def test_exactly_the_cookies_that_a_browser_sends_to_the_moodle_go(session, cookies, address, line, is_removed):
    site = parse_address(address)
    cookies.write_text(HEADER + line, encoding='utf-8')
    for option, value in (('moodle_domain', site.domain), ('moodle_path', site.path), ('use_http', site.use_http)):
        session.config.set_property(option, value)

    log_out(session)

    assert cookies.read_text(encoding='utf-8') == HEADER + ('' if is_removed else line)


def test_the_file_stays_the_same_one_if_it_is_a_link(session, workdir, cookies):
    target = workdir / 'elsewhere.txt'
    cookies.rename(target)
    try:
        cookies.symlink_to(target)
    except OSError:
        pytest.skip('This system allows no links')

    log_out(session)

    assert cookies.is_symlink()
    assert target.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES


@pytest.mark.parametrize('before', ['https://www.uni.example/', 'http://uni.example/', 'https://Uni.example:443/'])
def test_another_spelling_of_the_address_is_the_same_account(session, fake_moodle, cookies, monkeypatch, before):
    site = parse_address(before)
    session.config.save_login(site, TOKEN, None, 7, VERSION)
    content = HEADER + cookie('uni.example') + cookie('www.uni.example')
    cookies.write_text(content, encoding='utf-8')
    monkeypatch.setattr(CoreHandler, 'fetch_account', lambda _: Account(7, VERSION))

    log_in_with_token(session, parse_address('https://uni.example/'), OTHER_TOKEN)

    assert cookies.read_text(encoding='utf-8') == content


@pytest.mark.parametrize(('saved', 'other'), [('uni.example', 'www.uni.example'), ('www.uni.example', 'uni.example')])
def test_at_the_other_spelling_only_the_cookies_of_moodle_go(session, cookies, saved, other):
    session.config.save_login(parse_address(f'https://{saved}/'), TOKEN, None, 7, VERSION)
    remembered_name = cookie(other).replace('MoodleSession', 'MOODLEID1_')
    of_the_website = cookie(other).replace('MoodleSession', 'login')
    content = HEADER + cookie(saved) + cookie(other) + remembered_name + OTHER_COOKIES + of_the_website
    cookies.write_text(content, encoding='utf-8')

    log_out(session)

    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES + of_the_website


def test_a_damaged_saved_port_does_not_stop_a_login(session, workdir, fake_moodle):
    site = session.config.get_moodle_URL()
    session.config.set_property('moodle_domain', 'uni.example:abc')
    fake_moodle.accepted_tokens.add(OTHER_TOKEN)

    log_in_with_token(session, site, OTHER_TOKEN)

    assert saved(workdir)['moodle_domain'] == site.domain


def test_a_new_login_of_the_same_account_keeps_all_cookies(session, cookies, fake_moodle):
    before = cookies.read_bytes()
    fake_moodle.accepted_tokens = {OTHER_TOKEN}

    log_in_with_token(session, session.config.get_moodle_URL(), OTHER_TOKEN)

    assert cookies.read_bytes() == before


def test_if_nobody_knows_whose_the_old_login_is_its_cookies_go(session, cookies, fake_moodle):
    session.config.remove_property('userid')
    fake_moodle.accepted_tokens = {OTHER_TOKEN}

    log_in_with_token(session, session.config.get_moodle_URL(), OTHER_TOKEN)

    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES


def test_the_same_token_is_the_same_account(session, cookies):
    session.config.remove_property('userid')
    before = cookies.read_bytes()

    log_in_with_token(session, session.config.get_moodle_URL(), TOKEN)

    assert cookies.read_bytes() == before


def test_a_new_configuration_in_an_old_folder_removes_the_cookies(workdir, fake_moodle, cookies):
    from moodle_dl.core.site_check import check_site

    write_config(workdir, fake_moodle)
    opts = make_opts(workdir)
    config = ConfigHelper(opts)
    # As --init does
    config.begin_anew()
    new_session = Session(opts, config)

    log_in_with_token(new_session, check_site(new_session, fake_moodle.base_url, allow_http=True).site, TOKEN)

    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES


def fail(*_, **__):
    raise PermissionError(13, 'Permission denied', 'Cookies.txt')


def test_a_new_login_waits_for_the_cookies_of_somebody_else(session, workdir, cookies, log_in_as_somebody_else):
    before = saved(workdir)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr('moodle_dl.moodle.cookie_file.replace_private_file', fail)
        with pytest.raises(OldCookiesError) as error:
            log_in_as_somebody_else()
    after_the_failure = saved(workdir)

    save_checked_login(session, error.value.login)

    assert after_the_failure == before
    assert saved(workdir)['token'] == OTHER_TOKEN
    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES
    assert OTHER_TOKEN not in str(error.value) + repr(error.value.login)


def test_an_account_that_the_moodle_does_not_confirm_counts_as_another_one(session, fake_moodle, cookies):
    fake_moodle.accepted_tokens = {OTHER_TOKEN}
    fake_moodle.ws['core_webservice_get_site_info'] = moodle_error('codingerror', 'Broken')

    log_in_with_token(session, session.config.get_moodle_URL(), OTHER_TOKEN)

    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES


# --- Servers without encryption that the user before has allowed ---

SERVERS = 'send_token_unencrypted_to'


@pytest.fixture
def allowed(session):
    session.config.set_property(SERVERS, ['files.uni.example'])
    session.opts.send_token_unencrypted_to = ['flag.uni.example']
    return session


def allowed_servers(session, workdir):
    return saved(workdir).get(SERVERS), session.opts.send_token_unencrypted_to


def test_a_new_login_of_the_same_account_keeps_the_allowed_servers(allowed, workdir, fake_moodle):
    fake_moodle.accepted_tokens = {OTHER_TOKEN}

    log_in_with_token(allowed, allowed.config.get_moodle_URL(), OTHER_TOKEN)

    assert allowed_servers(allowed, workdir) == (['files.uni.example'], ['flag.uni.example'])


@pytest.mark.parametrize('logs_out_first', [False, True])
def test_somebody_else_gets_no_allowed_servers(
    allowed, workdir, caplog, monkeypatch, log_in_as_somebody_else, logs_out_first
):
    if logs_out_first:
        log_out(allowed)
    written = []
    write = ConfigFile.replace
    monkeypatch.setattr(
        ConfigFile, 'replace', lambda file, content: written.append(json.loads(content)) or write(file, content)
    )

    log_in_as_somebody_else()

    # The new token never stands beside the servers.
    assert [SERVERS in content for content in written] == [False]
    assert allowed_servers(allowed, workdir) == (None, [])
    assert 'No server without encryption is allowed any more' in caplog.text


def test_servers_that_another_program_allowed_for_somebody_else_do_not_stay(session, workdir, log_in_as_somebody_else):
    other_program = ConfigHelper(make_opts(workdir))
    other_program.load()
    other_program.allow_servers_without_encryption(['files.uni.example'])

    log_in_as_somebody_else()

    assert allowed_servers(session, workdir)[0] is None


def test_a_login_removes_the_cookies_of_the_account_that_another_program_logged_in(
    session, workdir, cookies, log_in_as_somebody_else
):
    "This program still knows the same account as the new login, but the cookies are of the other one by now."
    own_login = CheckedLogin(session.config.get_moodle_URL(), TOKEN, None, 7, VERSION, is_account_confirmed=True)
    other_program = Session(make_opts(workdir), ConfigHelper(make_opts(workdir)))
    other_program.config.load()
    save_checked_login(other_program, replace(own_login, token=OTHER_TOKEN, user_id=OTHER_USER))
    cookies.write_text(HEADER + COOKIES_OF_THE_MOODLE + OTHER_COOKIES, encoding='utf-8')

    save_checked_login(session, own_login)

    assert saved(workdir)['token'] == TOKEN
    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES


def test_a_logout_removes_the_login_of_another_program_and_its_cookies(session, workdir, cookies):
    other_program = ConfigHelper(make_opts(workdir))
    other_program.load()
    session.config.remove_login()
    other_program.load()
    session.config.set_property('token', OTHER_TOKEN)

    assert log_out(Session(make_opts(workdir), other_program))

    assert 'token' not in saved(workdir)
    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES


def test_an_account_that_nobody_confirms_gets_no_allowed_servers(allowed, workdir, fake_moodle):
    fake_moodle.accepted_tokens = {OTHER_TOKEN}
    fake_moodle.ws['core_webservice_get_site_info'] = moodle_error('codingerror', 'Broken')

    log_in_with_token(allowed, allowed.config.get_moodle_URL(), OTHER_TOKEN)

    assert allowed_servers(allowed, workdir) == (None, [])


def test_the_same_number_at_another_moodle_gets_no_allowed_servers(allowed, workdir):
    site = allowed.config.get_moodle_URL()
    allowed.config.set_property('moodle_domain', '127.0.0.1:1')
    allowed.config.set_property('token', OTHER_TOKEN)

    log_in_with_token(allowed, site, TOKEN)

    assert allowed_servers(allowed, workdir) == (None, [])


@pytest.mark.parametrize('left', ['token', 'userid'])
def test_a_damaged_login_was_a_login_of_somebody(allowed, workdir, left):
    site = allowed.config.get_moodle_URL()
    allowed.config.set_property('userid', OTHER_USER)
    for key in {'moodle_domain', 'moodle_path', 'token', 'userid'} - {left}:
        allowed.config.remove_property(key)

    log_in_with_token(allowed, site, TOKEN)

    assert allowed_servers(allowed, workdir) == (None, [])


def test_the_first_login_keeps_what_was_allowed_before_it(allowed, workdir):
    site = allowed.config.get_moodle_URL()
    allowed.config.remove_login()
    for key in ('moodle_domain', 'moodle_path'):
        allowed.config.remove_property(key)

    log_in_with_token(allowed, site, TOKEN)

    assert allowed_servers(allowed, workdir) == (['files.uni.example'], ['flag.uni.example'])


def test_a_login_that_can_not_be_saved_leaves_the_allowed_servers(
    allowed, workdir, monkeypatch, log_in_as_somebody_else
):
    before = saved(workdir)
    monkeypatch.setattr('moodle_dl.config_file.replace_private_file', fail)

    with pytest.raises(PermissionError):
        log_in_as_somebody_else()

    assert saved(workdir) == before
    assert allowed.opts.send_token_unencrypted_to == ['flag.uni.example']


# --- A run that goes on in another thread or program ---


@pytest.fixture
def run(workdir, fake_moodle, session):
    "A run of the first login, with its own copy of the config. It gets a new cookie."
    fake_moodle.enable_web_login()
    config, opts = load_configured(workdir, fake_moodle, userid=7, version=VERSION)
    client = RequestHelper(config, opts, config.get_moodle_URL(), TOKEN)
    handler = CookieHandler(client, VERSION, config, opts)
    return lambda: handler.check_and_fetch_cookies(PRIVATE_TOKEN, 7)


def has_cookies_of_the_moodle(workdir) -> bool:
    path = workdir / 'Cookies.txt'
    return path.exists() and '127.0.0.1\t' in path.read_text(encoding='utf-8')


def test_a_run_keeps_its_cookies_as_long_as_its_login_is_saved(workdir, run):
    assert run()

    assert has_cookies_of_the_moodle(workdir)


ENDS_OF_THE_LOGIN = {
    'logout': lambda session, _: log_out(session),
    'somebody else': lambda _, log_in_as_somebody_else: log_in_as_somebody_else(),
}


@pytest.mark.parametrize('end', ENDS_OF_THE_LOGIN.values(), ids=ENDS_OF_THE_LOGIN)
def test_a_run_that_writes_cookies_after_the_end_of_its_login_removes_them(
    session, workdir, run, log_in_as_somebody_else, end
):
    end(session, log_in_as_somebody_else)

    assert not run()

    assert not has_cookies_of_the_moodle(workdir)


@pytest.mark.parametrize('end', ENDS_OF_THE_LOGIN.values(), ids=ENDS_OF_THE_LOGIN)
def test_the_end_of_a_login_finds_cookies_that_a_run_writes_in_between(
    session, workdir, run, log_in_as_somebody_else, monkeypatch, end
):
    "The run looks at the config before it is changed, and it writes after the cookies were removed for the first time."
    change = session.config._file.replace
    results = []

    def run_and_change(content):
        results.append(run())
        change(content)

    monkeypatch.setattr(session.config._file, 'replace', run_and_change)

    end(session, log_in_as_somebody_else)

    assert results == [True]
    assert not has_cookies_of_the_moodle(workdir)


def test_a_run_keeps_the_cookies_after_a_new_login_of_the_same_account(session, workdir, run, fake_moodle):
    fake_moodle.accepted_tokens.add(OTHER_TOKEN)
    log_in_with_token(session, session.config.get_moodle_URL(), OTHER_TOKEN)

    assert run()

    assert has_cookies_of_the_moodle(workdir)


@pytest.mark.parametrize('end', ENDS_OF_THE_LOGIN.values(), ids=ENDS_OF_THE_LOGIN)
def test_a_program_that_ends_while_it_tests_its_cookie_leaves_none(
    session, workdir, run, log_in_as_somebody_else, monkeypatch, end
):
    def end_the_program(_):
        raise SystemExit

    monkeypatch.setattr(CookieHandler, 'test_cookies', end_the_program)
    end(session, log_in_as_somebody_else)

    with contextlib.suppress(SystemExit):
        run()

    assert not has_cookies_of_the_moodle(workdir)


def test_a_run_notices_the_logout_also_without_a_saved_address(session, workdir, run):
    log_out(session)
    session.config.remove_property('moodle_domain')

    assert not run()

    assert not has_cookies_of_the_moodle(workdir)


def test_a_user_id_in_quotes_is_the_same_account_for_a_login_and_for_a_run(session, workdir, run, fake_moodle):
    session.config.set_property('userid', '7')
    fake_moodle.accepted_tokens.add(OTHER_TOKEN)
    assert run()
    before = (workdir / 'Cookies.txt').read_bytes()

    log_in_with_token(session, session.config.get_moodle_URL(), OTHER_TOKEN)
    after_the_login = (workdir / 'Cookies.txt').read_bytes()
    session.config.set_property('userid', '7')

    assert run()
    assert after_the_login == before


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


def test_a_logout_without_a_saved_address_removes_the_login(session, workdir):
    session.config.remove_property('moodle_domain')

    assert log_out(session)

    assert 'token' not in saved(workdir)


def test_a_second_logout_changes_nothing(session, workdir):
    log_out(session)
    before = (workdir / 'config.json').read_bytes()

    assert not log_out(session)
    assert (workdir / 'config.json').read_bytes() == before


def test_a_second_logout_removes_a_cookie_that_was_left_behind(session, cookies):
    log_out(session)
    cookies.write_text(HEADER + COOKIES_OF_THE_MOODLE + OTHER_COOKIES, encoding='utf-8')

    assert not log_out(session)

    assert cookies.read_text(encoding='utf-8') == HEADER + OTHER_COOKIES


def test_the_moodle_does_not_hear_of_a_logout(session, fake_moodle):
    log_out(session)

    assert fake_moodle.requests == []


@pytest.mark.parametrize(
    'place', ['moodle_dl.moodle.cookie_file.replace_private_file', 'moodle_dl.config_file.replace_private_file']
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


ACCOUNTS = {
    'the same': ({'userid': 7}, False),
    'somebody else': ({'userid': 9}, True),
    'another moodle': ({'userid': 7, 'moodle_domain': '127.0.0.1:1'}, True),
    'not known': ({}, False),
}


@pytest.mark.parametrize(('saved', 'is_another'), ACCOUNTS.values(), ids=ACCOUNTS)
def test_another_account_is_recognised_before_anything_is_saved(session, fake_moodle, saved, is_another):
    site = session.config.get_moodle_URL()
    session.config.remove_property('userid')
    for key, value in saved.items():
        session.config.set_property(key, value)

    session.config.set_property('token', OTHER_TOKEN)

    login = check_token(session, site, TOKEN)

    assert is_of_another_account(session, login) is is_another
    assert login.full_name == 'Robin Example'
    assert session.config.get_token() == OTHER_TOKEN
