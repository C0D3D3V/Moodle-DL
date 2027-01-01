"When a login asks whether the Moodle has moved, and what it saves for the next run."

import sqlite3
from dataclasses import replace

import pytest

from moodle_dl.answer_store import AnswerStore
from moodle_dl.core.login import CheckedLogin, find_former_moodle, is_of_another_account, log_out, save_checked_login
from moodle_dl.core.session import Session
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.former_addresses import AddressChange
from moodle_dl.moved_database import change_address
from moodle_dl.types import File
from tests.config_on_disk import edit
from tests.conftest import load_configured
from tests.fake_moodle import FakeMoodle
from tests.moved_moodle import parse

OLD, NEW, THIRD = 'https://moodle.old.example/', 'https://moodle.new.example/', 'https://campus.example/'


def add_file(session, site, content_type='file', name='webservice/pluginfile.php/11/mod_resource/content/1/a.pdf'):
    file = File(501, 'Week', 1, 'Notes', '/', 'a.pdf', f'{site}{name}', 5, 1, 'resource', content_type, False)
    file.saved_to = '/a.pdf'
    StateRecorder(session.config, session.opts).save_file(file, 101, 'Algebra')


@pytest.fixture
def session(workdir):
    config, opts = load_configured(workdir, FakeMoodle(base_url=OLD), userid=7, use_http=False, token='old')
    return Session(opts, config)


def login_at(site, user_id=7):
    return CheckedLogin(parse(site), 'b' * 32, None, user_id, 2024100700, is_account_confirmed=True)


def test_files_of_the_old_address_are_the_reason_to_ask(session):
    add_file(session, OLD)

    assert find_former_moodle(session, login_at(NEW)) == parse(OLD)


@pytest.mark.parametrize(
    'case', ['same address', 'www', 'no encryption', 'another user', 'nothing stored', 'files of both', 'only a link']
)
def test_nobody_is_asked_without_a_reason(session, case):
    if case == 'only a link':
        add_file(session, OLD, 'description-url')
    elif case != 'nothing stored':
        add_file(session, OLD)
    if case == 'files of both':
        add_file(session, NEW)
    site = {'same address': OLD, 'www': 'https://www.moodle.old.example/', 'no encryption': OLD.replace('s:', ':')}

    assert (
        find_former_moodle(session, login_at(site.get(case, NEW), user_id=8 if case == 'another user' else 7)) is None
    )


def test_a_link_to_the_new_address_does_not_count(session):
    add_file(session, OLD)
    add_file(session, NEW, 'description-url')

    assert find_former_moodle(session, login_at(NEW)) is not None


def test_a_remembered_answer_is_enough(session, workdir):
    add_file(session, OLD, 'description', name='')
    assert find_former_moodle(session, login_at(NEW)) is None
    AnswerStore(str(workdir / 'moodle_state.db'), OLD, 7).save(503, 'request', {}, 1, False)

    assert find_former_moodle(session, login_at(NEW)) is not None


def test_after_a_log_out_the_user_is_asked_too(session):
    add_file(session, OLD)
    log_out(session)

    assert find_former_moodle(session, login_at(NEW)) is not None


def test_a_damaged_database_asks_the_user(session, workdir):
    (workdir / 'moodle_state.db').write_bytes(b'no database' * 1000)

    assert find_former_moodle(session, login_at(NEW)) == parse(OLD)


def test_the_yes_is_written_together_with_the_login(session, monkeypatch):
    add_file(session, OLD)
    session.config.set_property('send_token_unencrypted_to', ['files.example'])
    writes = []
    write = session.config._file.replace
    monkeypatch.setattr(session.config._file, 'replace', lambda content: (writes.append(content), write(content)))
    login = replace(login_at(NEW), moved_from=parse(OLD))

    save_checked_login(session, login)

    assert len(writes) == 1
    assert (session.config.get_token(), session.config.get_property('moodle_moved_from')) == (login.token, OLD)
    # It is the same account.
    assert session.config.get_servers_allowed_without_encryption() == ['files.example']


@pytest.fixture
def moved_session(session):
    "The yes is saved, and no run has followed yet."
    add_file(session, OLD)
    save_checked_login(session, replace(login_at(NEW), moved_from=parse(OLD)))
    return session


def test_the_next_login_at_the_new_address_asks_nothing_and_keeps_the_yes(moved_session):
    login = login_at(NEW)

    assert find_former_moodle(moved_session, login) is None
    assert not is_of_another_account(moved_session, login)
    save_checked_login(moved_session, login)
    assert moved_session.config.get_property('moodle_moved_from') == OLD


def test_a_login_at_the_old_address_takes_the_yes_back(moved_session):
    login = login_at(OLD)

    assert find_former_moodle(moved_session, login) is None
    assert not is_of_another_account(moved_session, login)
    save_checked_login(moved_session, login)
    assert moved_session.config.get_property_or('moodle_moved_from') is None


@pytest.mark.parametrize('user_id', [7, 8])
def test_a_yes_taken_back_at_another_spelling_lets_the_files_follow(moved_session, user_id):
    save_checked_login(moved_session, login_at(OLD.replace('://', '://www.'), user_id))

    assert moved_session.config.get_property_or('moodle_moved_from') == (OLD if user_id == 7 else None)


@pytest.mark.parametrize('has_moved', [True, False])
def test_a_login_at_a_third_address_asks_about_the_files_and_not_about_the_last_login(moved_session, has_moved):
    login = login_at(THIRD)

    former = find_former_moodle(moved_session, login)
    save_checked_login(moved_session, replace(login, moved_from=former) if has_moved else login)

    assert former == parse(OLD)
    assert moved_session.config.get_property_or('moodle_moved_from') == (OLD if has_moved else None)


def test_a_yes_does_not_make_another_user_the_same_account(session):
    add_file(session, OLD)
    session.config.set_property('send_token_unencrypted_to', ['files.example'])
    login = replace(login_at(NEW, user_id=99), moved_from=parse(OLD))

    assert is_of_another_account(session, login)
    save_checked_login(session, login)
    assert session.config.get_servers_allowed_without_encryption() == []


@pytest.mark.parametrize('site', [OLD, THIRD])
def test_if_only_the_note_is_left_of_a_move_the_question_is_about_the_new_address(moved_session, workdir, site):
    change_address(str(workdir / 'moodle_state.db'), AddressChange(parse(OLD), parse(NEW)))

    assert find_former_moodle(moved_session, login_at(site)) == parse(NEW)


HTTP, WWW = OLD.replace('https', 'http'), OLD.replace('://', '://www.')
BOTH = WWW.replace('https', 'http')


@pytest.mark.parametrize(
    ('before', 'after'), [(HTTP, OLD), (OLD, HTTP), (WWW, OLD), (BOTH, OLD), (OLD, BOTH), (HTTP, WWW)]
)
@pytest.mark.parametrize('user_id', [7, 8])
def test_another_spelling_of_the_address_needs_no_question(session, workdir, before, after, user_id):
    session.config.save_login(parse(before), 'old', None, 7, 2024100700)
    add_file(session, before)
    login = login_at(after, user_id)

    assert find_former_moodle(session, login) is None
    save_checked_login(session, login)

    assert session.config.get_property_or('moodle_moved_from') == (before if user_id == 7 else None)
    if user_id == 7:
        change = AddressChange(parse(before), parse(after))
        assert change_address(str(workdir / 'moodle_state.db'), change) is not None
        assert change_address(str(workdir / 'moodle_state.db'), change) is None


def test_a_waiting_move_is_followed_from_where_the_files_are(moved_session):
    save_checked_login(moved_session, login_at(NEW.replace('://', '://www.')))

    assert moved_session.config.get_property('moodle_moved_from') == OLD


def test_if_only_the_note_is_left_of_a_move_a_change_of_the_spelling_is_followed(moved_session, workdir):
    change_address(str(workdir / 'moodle_state.db'), AddressChange(parse(OLD), parse(NEW)))

    save_checked_login(moved_session, login_at(NEW.replace('://', '://www.')))

    assert moved_session.config.get_property('moodle_moved_from') == NEW


def test_a_damaged_database_does_not_stop_a_login_while_a_move_waits(moved_session, workdir):
    (workdir / 'moodle_state.db').write_bytes(b'no database' * 100)

    save_checked_login(moved_session, login_at(NEW.replace('://', '://www.')))

    assert moved_session.config.get_property('moodle_moved_from') == OLD


def test_the_old_spelling_again_before_the_next_run_moves_nothing(session, workdir):
    add_file(session, OLD)
    for site in (WWW, OLD):
        save_checked_login(session, login_at(site))

    # Also right if a run was killed after it had moved the files
    assert session.config.get_property('moodle_moved_from') == WWW
    assert change_address(str(workdir / 'moodle_state.db'), AddressChange(parse(WWW), parse(OLD))) is None


@pytest.mark.parametrize('case', ['login', 'login after another one', 'logout'])
def test_nobody_waits_for_the_database_while_config_json_is_locked(moved_session, workdir, monkeypatch, case):
    "A run can keep it busy for seconds, and every other program that wants to save would wait."
    # As in a folder that was moved. Only the database can tell where the cookies are then.
    edit(workdir / 'config.json', misc_files_path=str(workdir.parent / 'old folder'))
    moved_session.config.load()
    if case == 'login after another one':
        edit(workdir / 'config.json', token='of-another-program')
    was_locked = []
    connect = sqlite3.connect

    def look_and_connect(*args, **options):
        was_locked.append((workdir / 'config.json.lock').exists())
        return connect(*args, **options)

    monkeypatch.setattr(sqlite3, 'connect', look_and_connect)

    if case == 'logout':
        log_out(moved_session)
    else:
        save_checked_login(moved_session, login_at(NEW.replace('://', '://www.')))

    assert was_locked
    assert not any(was_locked)
    if case == 'login after another one':
        # As if the database could not be read
        assert moved_session.config.get_property('moodle_moved_from') == OLD
