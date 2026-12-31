"""A Moodle gets another address, and the student logs in there."""

import logging

import pytest

from moodle_dl.core.login import check_token, is_of_another_account, save_checked_login
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import sync as run_sync
from moodle_dl.failures import MovedMoodleError
from tests.conftest import load_configured
from tests.fake_moodle import TOKEN, add_course_with_two_files
from tests.moved_moodle import many_names, parse

OLD, NEW = 'http://moodle.uni.example:{http_port}', 'http://learn.uni.example:{http_port}'
OTHER_TOKEN = '0f' * 16


@pytest.fixture
def names(monkeypatch):
    with many_names(monkeypatch) as names:
        yield names


@pytest.fixture
def moved_session(names, workdir):
    old, new = (names.address(template) for template in (OLD, NEW))
    site, moved = names.add_moodle(old), names.add_moodle(new)
    add_course_with_two_files(moved, b'%PDF-1.4 x')
    config, opts = load_configured(workdir, site, userid=site.user_id)
    names.target_of = {old: new}
    moved.accepted_tokens.add(OTHER_TOKEN)
    return Session(opts, config), moved


@pytest.mark.parametrize('token', [TOKEN, OTHER_TOKEN])
def test_the_same_user_at_the_new_address_is_no_other_account(names, moved_session, workdir, token):
    session, moved = moved_session
    with pytest.raises(MovedMoodleError):
        run_sync(session, RunControl(), [])
    cookies = workdir / 'Cookies.txt'
    row = 'learn.uni.example\tFALSE\t/\tFALSE\t0\tMoodleSession\tx\n'
    cookies.write_text('# Netscape HTTP Cookie File\n' + row, encoding='utf-8')

    session.config.set_property('send_token_unencrypted_to', ['files.uni.example'])
    login = check_token(session, parse(moved.base_url), token)
    names.received.clear()

    assert not is_of_another_account(session, login)
    # Only the public settings are asked there, and only without the equal token.
    assert not any(token in text for _, text in names.received)
    assert (names.received == []) is (token == TOKEN)
    save_checked_login(session, login)
    assert session.config.get_servers_allowed_without_encryption() == ['files.uni.example']
    # Nobody can prove whose cookies they are, and new ones cost nothing.
    assert ('MoodleSession' in cookies.read_text(encoding='utf-8')) is (token == TOKEN)
    assert run_sync(session, RunControl(), []) == []


@pytest.mark.parametrize('case', ['no redirect', 'another user', 'leads elsewhere'])
def test_without_evidence_it_is_another_account(names, moved_session, case):
    session, moved = moved_session
    old = names.address(OLD)
    if case == 'no redirect':
        names.target_of = {}
    elif case == 'another user':
        moved.user_id = 8
    else:
        names.target_of[old] = names.address('http://third.uni.example:{http_port}')
        names.add_moodle(names.target_of[old])

    login = check_token(session, parse(moved.base_url), OTHER_TOKEN)

    assert is_of_another_account(session, login)


def test_the_message_of_a_run_names_only_the_new_server(moved_session, caplog):
    session, moved = moved_session
    caplog.set_level(logging.DEBUG)

    with pytest.raises(MovedMoodleError) as error:
        run_sync(session, RunControl(), [])

    assert f'probably at {moved.domain}.' in str(error.value)
    assert TOKEN not in str(error.value) + caplog.text
