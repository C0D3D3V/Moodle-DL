"The student logs in at another address on the command line, and the files in the folder are from the old one."

import contextlib
import json
import sqlite3

import pytest

from moodle_dl.answer_store import AnswerStore
from moodle_dl.cli import moodle_wizard
from moodle_dl.cli.moodle_wizard import MoodleWizard
from moodle_dl.config import ConfigHelper
from moodle_dl.core.moved_moodle import read_former_address
from moodle_dl.core.session import Session
from moodle_dl.moodle.former_addresses import AddressChange
from moodle_dl.moved_database import change_address
from tests.conftest import load_configured, make_opts, run_cli, sync, write_config
from tests.fake_moodle import TOKEN, add_course_with_two_files
from tests.moved_moodle import parse

OLD = 'https://moodle.old.example/'


def forget_moves(workdir):
    with contextlib.closing(sqlite3.connect(workdir / 'moodle_state.db')) as connection:
        connection.execute('DROP TABLE former_addresses;')


@pytest.fixture
def archive(workdir, fake_moodle):
    "The files are from the old address, where nobody answers any more."
    add_course_with_two_files(fake_moodle, b'%PDF-1.4 x')
    sync(*load_configured(workdir, fake_moodle, userid=7))
    change_address(str(workdir / 'moodle_state.db'), AddressChange(parse(fake_moodle.base_url), parse(OLD)))
    forget_moves(workdir)
    for copy in workdir.glob('moodle_state.before_move*'):
        copy.unlink()
    write_config(workdir, fake_moodle, moodle_domain='moodle.old.example', use_http=False, token='old', userid=7)
    fake_moodle.downloads.clear()
    return workdir


def saved(workdir):
    return json.loads((workdir / 'config.json').read_text(encoding='utf-8'))


@pytest.fixture
def log_in(monkeypatch, archive, fake_moodle):
    def log_in(choice):
        menus = []
        monkeypatch.setattr(moodle_wizard, '_is_terminal', lambda: True)
        monkeypatch.setattr(moodle_wizard.Cutie, 'select', lambda options: menus.append(options) or choice)
        monkeypatch.setattr(moodle_wizard, 'getpass', lambda _prompt: 'correct horse')
        opts = make_opts(archive, '--init', '--username', 'student')
        config = ConfigHelper(opts)
        config.load()
        monkeypatch.setattr('builtins.input', lambda _prompt: fake_moodle.base_url)
        # A test server has no encryption.
        monkeypatch.setattr(moodle_wizard, '_ask_to_go_on', lambda *_: None)
        MoodleWizard(config, opts).interactively_acquire_token()
        return menus

    return log_in


def test_a_yes_is_saved_with_the_login_and_the_next_run_follows(log_in, archive, fake_moodle, capsys):
    menus = log_in(1)

    assert menus == [
        [
            'Do not log in, I am not sure',
            'Yes, it has moved: go on with my files',
            'No, this is another Moodle',
        ]
    ]
    output = ''.join(capsys.readouterr())
    assert 'The files in this folder are from moodle.old.example. Now you are logging in at ' in output
    assert 'This is another account' not in output
    assert (saved(archive)['token'], saved(archive)['moodle_moved_from']) == (TOKEN, OLD)
    result = run_cli('--path', str(archive))
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'Your Moodle has a new address now' in result.stdout + result.stderr
    assert 'moodle_moved_from' not in saved(archive)
    assert fake_moodle.downloads == []
    assert len(list(archive.glob('moodle_state.before_move*'))) == 1


def test_who_is_not_sure_keeps_the_old_login(log_in, archive):
    before = saved(archive)

    with pytest.raises(SystemExit):
        log_in(0)

    assert saved(archive) == before


def test_another_moodle_changes_nothing_in_the_archive(log_in, archive):
    log_in(2)

    assert saved(archive)['token'] == TOKEN
    assert 'moodle_moved_from' not in saved(archive)


def test_a_script_is_told_of_the_option(archive, fake_moodle, monkeypatch, capsys):
    monkeypatch.setattr('builtins.input', lambda _prompt: fake_moodle.base_url)
    config = ConfigHelper(make_opts(archive))
    config.load()

    MoodleWizard(config, make_opts(archive, '--init', '--token', TOKEN)).interactively_acquire_token()

    output = ''.join(capsys.readouterr())
    assert f'run Moodle-DL once with --moodle-moved-from {OLD} before the next run' in output
    assert 'This is another account' not in output
    assert saved(archive)['token'] == TOKEN
    assert 'moodle_moved_from' not in saved(archive)


@pytest.mark.parametrize('address', [OLD, 'moodle.old.example', 'http://moodle.old.example'])
def test_the_option_moves_the_archive_in_the_same_run(archive, fake_moodle, address):
    write_config(archive, fake_moodle, userid=7)

    result = run_cli('--path', str(archive), '--moodle-moved-from', address)

    assert result.returncode == 0, result.stdout + result.stderr
    assert 'moodle_moved_from' not in saved(archive)
    assert fake_moodle.downloads == []


def test_the_option_is_the_yes_of_a_script_that_logs_in(archive, fake_moodle):
    write_config(archive, fake_moodle, userid=7, token='old')

    result = run_cli('--path', str(archive), '--new-token', '--token', TOKEN, '--moodle-moved-from', OLD)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (saved(archive)['token'], saved(archive)['moodle_moved_from']) == (TOKEN, OLD)


@pytest.mark.parametrize('login', [[], ['--new-token', '--token', TOKEN]])
@pytest.mark.parametrize('address', ['foreign', 'present', 'damaged'])
def test_an_address_without_files_changes_nothing(archive, fake_moodle, address, login):
    write_config(archive, fake_moodle, userid=7, token='old')
    before = saved(archive), (archive / 'moodle_state.db').read_bytes()
    address = {'foreign': 'https://other.example', 'present': fake_moodle.base_url, 'damaged': 'https://['}[address]

    result = run_cli('--path', str(archive), *login, '--moodle-moved-from', address)

    assert result.returncode == 1
    reason = {
        'https://other.example': 'This folder has no files from https://other.example/',
        fake_moodle.base_url: f'Your Moodle is at {fake_moodle.base_url} now',
        'https://[': '',
    }[address]
    assert reason in result.stdout + result.stderr
    assert (saved(archive), (archive / 'moodle_state.db').read_bytes()) == before


def test_a_new_configuration_can_have_the_option_too(archive, fake_moodle, monkeypatch):
    (archive / 'config.json').unlink()
    monkeypatch.setattr('builtins.input', lambda _prompt: fake_moodle.base_url)
    opts = make_opts(archive, '--init', '--token', TOKEN, '--moodle-moved-from', OLD)

    MoodleWizard(ConfigHelper(opts), opts).interactively_acquire_token()

    assert saved(archive)['moodle_moved_from'] == OLD


@pytest.mark.parametrize('has_moved_back', [False, True])
def test_a_script_can_have_the_option_in_each_run(archive, fake_moodle, has_moved_back):
    write_config(archive, fake_moodle, userid=7, token='old')
    if has_moved_back:
        here = parse(fake_moodle.base_url)
        change_address(str(archive / 'moodle_state.db'), AddressChange(parse(OLD), here)).unlink()
        forget_moves(archive)
        change_address(str(archive / 'moodle_state.db'), AddressChange(here, parse(OLD))).unlink()

    for _day in range(2):
        login = run_cli('--path', str(archive), '--new-token', '--token', TOKEN, '--moodle-moved-from', OLD)
        run = run_cli('--path', str(archive), '--moodle-moved-from', OLD)
        assert (login.returncode, run.returncode) == (0, 0), login.stdout + login.stderr + run.stdout + run.stderr

    assert 'The files in this folder are not from moodle.old.example any more.' in run.stdout + run.stderr
    assert fake_moodle.downloads == []
    assert len(list(archive.glob('moodle_state.before_move*'))) == 1


def test_a_script_can_name_the_same_address_without_encryption_in_each_run(archive, fake_moodle):
    https = parse(fake_moodle.base_url.replace('http:', 'https:'))
    change_address(str(archive / 'moodle_state.db'), AddressChange(parse(OLD), https))
    session = Session(make_opts(archive), ConfigHelper(make_opts(archive)))

    assert read_former_address(session, https.url_for_links, parse(fake_moodle.base_url)) == https
    change_address(str(archive / 'moodle_state.db'), AddressChange(https, parse(fake_moodle.base_url)))
    assert read_former_address(session, https.url_for_links, parse(fake_moodle.base_url)) is None


def test_another_spelling_in_the_option_is_not_followed_again(archive, fake_moodle):
    www = parse('https://www.moodle.old.example/')
    AnswerStore(str(archive / 'moodle_state.db'), OLD, 7).save(503, 'request', {}, 1, False)
    change_address(str(archive / 'moodle_state.db'), AddressChange(parse(OLD), www))
    session = Session(make_opts(archive), ConfigHelper(make_opts(archive)))

    assert read_former_address(session, 'moodle.old.example', www) is None


def test_with_the_option_another_account_can_not_log_in(archive, fake_moodle):
    write_config(archive, fake_moodle, userid=99, token='old')
    before = saved(archive), (archive / 'moodle_state.db').read_bytes()

    result = run_cli('--path', str(archive), '--new-token', '--token', TOKEN, '--moodle-moved-from', OLD)

    assert result.returncode == 1
    assert 'The files in this folder are from another account. Nothing was changed.' in result.stdout + result.stderr
    assert (saved(archive), (archive / 'moodle_state.db').read_bytes()) == before


def test_a_wrong_address_in_the_option_ends_before_the_password(archive, fake_moodle, monkeypatch, capsys):
    monkeypatch.setattr(moodle_wizard, '_is_terminal', lambda: True)
    monkeypatch.setattr(moodle_wizard, '_ask_to_go_on', lambda *_: None)
    monkeypatch.setattr('builtins.input', lambda _prompt: fake_moodle.base_url)
    monkeypatch.setattr(moodle_wizard, 'getpass', lambda _prompt: pytest.fail('The password was asked for'))
    opts = make_opts(archive, '--init', '--username', 'student', '--moodle-moved-from', 'https://typo.example')
    config = ConfigHelper(opts)
    config.load()

    with pytest.raises(SystemExit):
        MoodleWizard(config, opts).interactively_acquire_token()

    assert 'This folder has no files from https://typo.example/. Nothing was changed.' in ''.join(capsys.readouterr())


def test_the_window_refuses_the_option(archive):
    result = run_cli('--path', str(archive), '--gui', '--moodle-moved-from', OLD)

    assert result.returncode == 2
    assert 'does not work with the window' in result.stderr


def test_a_script_needs_no_option_if_only_the_encryption_changes(archive, fake_moodle, monkeypatch, capsys):
    https = parse(fake_moodle.base_url.replace('http:', 'https:'))
    change_address(str(archive / 'moodle_state.db'), AddressChange(parse(OLD), https)).unlink()
    write_config(archive, fake_moodle, use_http=False, token='old', userid=7)
    monkeypatch.setattr('builtins.input', lambda _prompt: fake_moodle.base_url)
    config = ConfigHelper(make_opts(archive))
    config.load()

    MoodleWizard(config, make_opts(archive, '--init', '--token', TOKEN)).interactively_acquire_token()
    runs = [run_cli('--path', str(archive)) for _day in range(2)]

    assert '--moodle-moved-from' not in ''.join(capsys.readouterr())
    assert [run.returncode for run in runs] == [0, 0]
    assert ['Your Moodle has a new address now' in run.stdout + run.stderr for run in runs] == [True, False]
    assert fake_moodle.downloads == []
    assert len(list(archive.glob('moodle_state.before_move*'))) == 1
