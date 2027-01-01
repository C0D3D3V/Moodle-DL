"""What the command line asks before a login, what it says without a terminal, and the logout."""

import json
import socket

import pytest

from moodle_dl.cli import moodle_wizard
from moodle_dl.cli.moodle_wizard import MoodleWizard
from moodle_dl.core.login import CheckedLogin
from moodle_dl.core.site_check import SiteCheck, SiteCheckError, SiteCheckKind, parse_address
from tests.conftest import load_configured, make_opts, run_cli, write_config
from tests.fake_moodle import TOKEN
from tests.fake_web_login import PUBLIC_CONFIG

ONLY_HTTP = (
    'This Moodle does not encrypt the connection. Others in the same network could read your password.'
    ' Nothing has been sent yet.'
)
OTHER_ADDRESS = 'This Moodle has another address than the one you entered: moodle.example. Go on only if you know it.'
LOGINS = {
    'web page': ['--sso'],
    'password': ['--username', 'student', '--password', 'geheim-7-secret'],
    'token': ['--token', TOKEN],
}


@pytest.mark.parametrize('options', LOGINS.values(), ids=LOGINS)
def test_without_a_terminal_a_login_never_gives_up_https(workdir, https_moodle, options):
    write_config(workdir, https_moodle, use_http=False)
    before = (workdir / 'config.json').read_bytes()
    https_moodle.web_login.redirects[PUBLIC_CONFIG] = 'http://127.0.0.1' + PUBLIC_CONFIG

    result = run_cli('--path', str(workdir), '--new-token', '--skip-cert-verify', *options)

    assert result.returncode == 1
    # No address can be typed there.
    expected = f'{ONLY_HTTP} To decide that, run moodle-dl --new-token once in a terminal.'
    assert expected in result.stdout + result.stderr
    assert len(https_moodle.requests) == 1
    assert (workdir / 'config.json').read_bytes() == before


def test_a_saved_login_with_http_goes_on_without_a_question(workdir, fake_moodle):
    write_config(workdir, fake_moodle)

    result = run_cli('--path', str(workdir), '--new-token', '--token', TOKEN)

    assert result.returncode == 0, result.stdout + result.stderr
    assert 'Found: Fake Moodle, 127.0.0.1' in result.stdout + result.stderr


class Terminal:
    "Answers of the user, and what the program then did"

    def __init__(self, monkeypatch, errors: dict[str, SiteCheckError], answers: list[bool], is_terminal: bool = True):
        self.questions = []
        self.checks = []
        self.logins = []

        def check_site(_session, address, *, allow_http):
            self.checks.append((address, allow_http))
            if address in errors and not (errors[address].kind is SiteCheckKind.ONLY_HTTP and allow_http):
                raise errors[address]
            return SiteCheck(parse_address(address), address, 'University')

        def ask(question):
            self.questions.append(question)
            return answers.pop(0)

        monkeypatch.setattr(moodle_wizard, 'check_site', check_site)
        monkeypatch.setattr(
            moodle_wizard, 'check_token', lambda _, site, token: CheckedLogin(site, token, None, 7, 1, True)
        )
        monkeypatch.setattr(moodle_wizard, 'is_of_another_account', lambda *_: False)
        monkeypatch.setattr(
            moodle_wizard, 'save_checked_login', lambda _, login: self.logins.append(login.site.url_base)
        )
        monkeypatch.setattr(moodle_wizard, '_is_terminal', lambda: is_terminal)
        monkeypatch.setattr(moodle_wizard.Cutie, 'prompt_yes_or_no', ask)


@pytest.fixture
def log_in(workdir, fake_moodle, monkeypatch):
    def type_address(address: str) -> None:
        monkeypatch.setattr('builtins.input', lambda _prompt: address)
        config, _ = load_configured(workdir, fake_moodle)
        MoodleWizard(config, make_opts(workdir, '--init', '--token', TOKEN)).interactively_acquire_token()

    return type_address


def only_http() -> SiteCheckError:
    return SiteCheckError(SiteCheckKind.ONLY_HTTP)


def other_address() -> SiteCheckError:
    return SiteCheckError(SiteCheckKind.OTHER_ADDRESS, address='http://moodle.example/', host='moodle.example')


def test_both_questions_come_one_after_the_other(monkeypatch, capsys, log_in):
    errors = {'old.example': other_address(), 'http://moodle.example/': only_http()}
    terminal = Terminal(monkeypatch, errors, [True, True])

    log_in('old.example')

    assert terminal.questions == ['Continue?', 'Continue without encryption?']
    assert terminal.logins == ['http://moodle.example/']
    output = ''.join(capsys.readouterr())
    assert output.index(OTHER_ADDRESS) < output.index(ONLY_HTTP) < output.index('Found: University, moodle.example')


def test_a_yes_to_http_does_not_count_for_another_address(monkeypatch, log_in):
    # Over http, the first Moodle names another one.
    errors = {'old.example': only_http(), 'http://moodle.example/': only_http()}
    terminal = Terminal(monkeypatch, errors, [True, True, True])
    check = moodle_wizard.check_site

    def name_another_address(session, address, *, allow_http):
        if address == 'old.example' and allow_http:
            raise other_address()
        return check(session, address, allow_http=allow_http)

    monkeypatch.setattr(moodle_wizard, 'check_site', name_another_address)

    log_in('old.example')

    assert terminal.questions == ['Continue without encryption?', 'Continue?', 'Continue without encryption?']


@pytest.mark.parametrize('error', [only_http(), other_address()], ids=['only http', 'other address'])
def test_a_no_ends_the_login(monkeypatch, capsys, log_in, error):
    terminal = Terminal(monkeypatch, {'http://uni.example': error}, [False])

    with pytest.raises(SystemExit) as end:
        log_in('http://uni.example')

    assert end.value.code == 1
    assert terminal.logins == []
    assert 'Nothing was changed.' in ''.join(capsys.readouterr())


def test_enter_means_no(monkeypatch):
    monkeypatch.setattr('readchar.readkey', lambda: '\r')
    monkeypatch.setattr(moodle_wizard, '_is_terminal', lambda: True)

    with pytest.raises(SystemExit):
        moodle_wizard._ask_to_go_on(only_http(), 'Continue without encryption?', '')


def test_without_a_terminal_another_address_is_named_and_nobody_is_asked(monkeypatch, capsys, log_in):
    terminal = Terminal(monkeypatch, {'old.example': other_address()}, [], is_terminal=False)

    with pytest.raises(SystemExit):
        log_in('old.example')

    assert terminal.questions == terminal.logins == []
    assert f'{OTHER_ADDRESS} If you know it, use this address.' in ''.join(capsys.readouterr())


def test_without_a_terminal_http_is_explained_and_nobody_is_asked(monkeypatch, capsys, log_in):
    terminal = Terminal(monkeypatch, {'uni.example': only_http()}, [], is_terminal=False)

    with pytest.raises(SystemExit):
        log_in('uni.example')

    assert terminal.questions == terminal.logins == []
    assert f'{ONLY_HTTP} To accept that, begin the address with http://.' in ''.join(capsys.readouterr())


def test_without_a_terminal_a_wrong_address_ends_the_login(monkeypatch, log_in):
    error = SiteCheckError(SiteCheckKind.NO_MOODLE)
    terminal = Terminal(monkeypatch, {'uni.example': error}, [], is_terminal=False)

    with pytest.raises(SystemExit):
        log_in('uni.example')

    assert len(terminal.checks) == 1


@pytest.mark.parametrize('options', [['--token', TOKEN], ['--username', 'student', '--password', 'correct horse']])
def test_cookies_of_somebody_else_that_stay_end_the_login(workdir, fake_moodle, options):
    write_config(workdir, fake_moodle, token='tokenofsomebodyelse', userid=9)
    before = (workdir / 'config.json').read_bytes()
    fail = (
        'from moodle_dl.core import login\n'
        'def fail(*_): raise PermissionError(13, "Permission denied", "Cookies.txt")\n'
        'login.remove_cookies_of = fail\n'
    )

    result = run_cli('--path', str(workdir), '--new-token', *options, prepare=fail)

    assert result.returncode == 1
    shown = result.stdout + result.stderr
    assert 'The new login has not been saved, because the cookies of the login before could not be deleted: ' in shown
    assert 'Close other programs that use this folder, then log in again.' in shown
    assert TOKEN not in shown
    assert (workdir / 'config.json').read_bytes() == before


def test_without_a_terminal_a_typed_http_is_accepted(monkeypatch, log_in):
    terminal = Terminal(monkeypatch, {'http://uni.example': only_http()}, [], is_terminal=False)

    log_in('http://uni.example')

    assert terminal.checks == [('http://uni.example', True)]
    assert terminal.logins == ['http://uni.example/']


def test_logout_twice(workdir, fake_moodle):
    write_config(workdir, fake_moodle)

    first = run_cli('--path', str(workdir), '--logout')
    second = run_cli('--path', str(workdir), '--logout')

    assert (first.returncode, second.returncode) == (0, 0)
    assert 'You are logged out. Your files and settings stay on this computer.' in first.stdout
    assert 'You were not logged in.' in second.stdout
    assert 'token' not in json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert fake_moodle.requests == []


def test_a_logout_that_fails_says_why(workdir, fake_moodle):
    write_config(workdir, fake_moodle)
    fail = (
        'from moodle_dl import config_file\n'
        'def fail(*_): raise PermissionError(13, "Permission denied", "config.json")\n'
        'config_file.replace_private_file = fail\n'
    )

    result = run_cli('--path', str(workdir), '--logout', prepare=fail)

    assert result.returncode == 1
    shown = result.stdout + result.stderr
    assert 'You are still logged in. The login could not be removed from this computer: ' in shown
    assert 'config.json' in shown
    assert TOKEN not in shown


# getpass() would ask in the terminal in which the tests run.
READ_PASSWORDS_FROM_THE_INPUT = 'from moodle_dl.cli import moodle_wizard; moodle_wizard.getpass = input'
FAILED_LOGINS = {
    'wrong password': (['--username', 'student', '--password', 'wrong'], '', 'Invalid login, please try again'),
    'typed wrong password': ([], 'student\nwrong\n', 'Invalid login, please try again'),
    'refused token': (['--token', 'refused'], '', 'Moodle does not accept this token.'),
    'unusable link': (['--sso'], 'https://uni.example/\n', 'This is not the answer of a login. Nothing was saved.'),
    'no input': ([], '', 'an answer is missing. Without a terminal, use --username and --password, or --token.'),
}


def assert_ends_with_one_message(result, message: str) -> None:
    shown = result.stdout + result.stderr
    assert result.returncode == 1
    assert shown.count(message) == 1
    assert 'Exception' not in shown
    assert 'Traceback' not in shown
    assert 'Please try again' not in shown


@pytest.mark.parametrize(('options', 'typed', 'message'), FAILED_LOGINS.values(), ids=FAILED_LOGINS)
def test_a_failed_login_ends_with_one_message(workdir, fake_moodle, options, typed, message):
    write_config(workdir, fake_moodle)

    result = run_cli(
        '--path', str(workdir), '--new-token', *options, prepare=READ_PASSWORDS_FROM_THE_INPUT, typed=typed
    )

    assert_ends_with_one_message(result, message)


@pytest.mark.parametrize(
    ('options', 'prepare', 'message'),
    [
        (['--new-token'], 'from moodle_dl.cli import moodle_wizard; moodle_wizard.getpass = stop', 'Stopped.'),
        (['--config'], 'import readchar; readchar.readkey = stop', 'Stopped. Completed settings are saved.'),
        (['--init'], 'import readchar; readchar.readkey = stop', 'Stopped. Completed settings are saved.'),
        (
            ['--change-notification-mail'],
            'import builtins, readchar; builtins.input = readchar.readkey = end',
            'Stopped.',
        ),
    ],
    ids=['password', 'config', 'init', 'ctrl d'],
)
def test_ctrl_c_and_ctrl_d_at_a_question_end_the_program_without_an_error(
    workdir, fake_moodle, options, prepare, message
):
    write_config(workdir, fake_moodle)
    fake_moodle.add_course(101, 'Analysis', [])

    result = run_cli(
        '--path',
        str(workdir),
        *options,
        prepare=f'def stop(*_): raise KeyboardInterrupt\ndef end(*_): raise EOFError\n{prepare}',
        typed='student\n',
    )

    assert_ends_with_one_message(result, message)


def test_an_end_of_the_input_in_a_terminal_does_not_name_the_ways_of_scripts(monkeypatch, capsys, log_in):
    Terminal(monkeypatch, {}, [])

    def end_the_input(*_):
        raise EOFError

    monkeypatch.setattr(moodle_wizard, 'check_token', end_the_input)

    with pytest.raises(SystemExit):
        log_in('uni.example')

    output = ''.join(capsys.readouterr())
    assert 'The login has ended, because an answer is missing.' in output
    assert 'Without a terminal' not in output


def test_a_site_that_does_not_answer_ends_the_login_with_one_message(workdir, fake_moodle):
    with socket.socket() as never_listening:
        never_listening.bind(('127.0.0.1', 0))
        write_config(workdir, fake_moodle, moodle_domain=f'127.0.0.1:{never_listening.getsockname()[1]}')

        result = run_cli('--path', str(workdir), '--new-token', '--token', TOKEN)

    assert_ends_with_one_message(result, 'Nothing answers at this address.')


def test_the_config_wizard_without_a_valid_login_ends_with_one_message(workdir, fake_moodle):
    write_config(workdir, fake_moodle)
    fake_moodle.expire_login()

    result = run_cli('--path', str(workdir), '--config')

    assert_ends_with_one_message(result, 'Your login has expired.')
