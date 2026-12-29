"""The menu with the ways to log in, and the question about another account, on the command line."""

import json

import pytest

from moodle_dl.cli import moodle_wizard
from moodle_dl.cli.moodle_wizard import MoodleWizard
from tests.conftest import load_configured, make_opts, run_cli, write_config
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN

PASSWORD, BROWSER = 'Log in with user name and password', 'Log in with my normal browser'
KEY = 'Log in with a token (only if you already have a key for the Moodle app)'
WARNING = 'This is another account than before: Robin Example.'


@pytest.fixture
def terminal(monkeypatch, workdir, fake_moodle):
    "Logs in with the saved address, and gives the menus that were shown"

    def log_in(choices: list[int], typed: list[str], options=(), answer: bool = True, **saved) -> list[tuple]:
        menus = []

        def select(options, selected_index):
            menus.append((options, selected_index))
            return choices.pop(0)

        monkeypatch.setattr(moodle_wizard, '_is_terminal', lambda: True)
        monkeypatch.setattr(moodle_wizard.Cutie, 'select', select)
        monkeypatch.setattr(moodle_wizard.Cutie, 'prompt_yes_or_no', lambda _question: answer)
        monkeypatch.setattr('builtins.input', lambda _prompt: typed.pop(0))
        monkeypatch.setattr(moodle_wizard, 'getpass', lambda _prompt: typed.pop(0))
        config, _ = load_configured(workdir, fake_moodle, token='an-older-token', **saved)
        wizard = MoodleWizard(config, make_opts(workdir, '--new-token', *options))
        wizard.interactively_acquire_token(use_stored_url=True)
        return menus

    return log_in


def provider(fake_moodle, name: str, number: int) -> dict:
    return {'name': name, 'url': f'{fake_moodle.base_url}auth/oauth2/login.php?id={number}'}


def test_the_menu_has_the_order_of_the_window(terminal, fake_moodle, monkeypatch):
    settings = fake_moodle.web_login.public_config()
    settings['identityproviders'] = [provider(fake_moodle, 'Nordhaven', 1), provider(fake_moodle, 'Microsoft', 2)]
    monkeypatch.setattr(type(fake_moodle.web_login), 'public_config', lambda _: settings)

    menus = terminal([2], ['student', 'correct horse'])

    assert menus == [(['Log in with Nordhaven', 'Log in with Microsoft', PASSWORD, BROWSER, KEY], 0)]


def test_after_an_error_the_menu_comes_again_with_the_same_way(terminal, workdir):
    menus = terminal([0, 2], ['student', 'wrong', TOKEN, PRIVATE_TOKEN])

    assert menus == [([PASSWORD, BROWSER, KEY], 0)] * 2
    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert (saved['token'], saved['privatetoken']) == (TOKEN, PRIVATE_TOKEN)


def test_an_option_goes_straight_to_its_way(terminal):
    assert terminal([], ['correct horse'], ['--username', 'student']) == []


def test_a_no_to_another_account_saves_nothing(terminal, workdir, capsys):
    with pytest.raises(SystemExit):
        terminal([0], ['student', 'correct horse'], answer=False, userid=9)

    output = ''.join(capsys.readouterr())
    assert 'This is another account. You are now Robin Example.' in output
    assert 'Nothing was changed.' in output
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['token'] == 'an-older-token'


def test_the_question_leaves_out_a_name_that_is_not_known(terminal, fake_moodle, workdir, capsys):
    fake_moodle.full_name = ''

    terminal([0], ['student', 'correct horse'], userid=9)

    output = ''.join(capsys.readouterr())
    assert f'This is another account. The folder {workdir} belongs to another account' in output


def test_the_warning_leaves_out_a_name_that_is_not_known(workdir, fake_moodle):
    fake_moodle.full_name = ''
    write_config(workdir, fake_moodle, token='an-older-token', userid=9)

    result = run_cli('--path', str(workdir), '--new-token', '--token', TOKEN)

    expected = f'This is another account than before. The folder {workdir} still has the files'
    assert expected in result.stdout + result.stderr


@pytest.mark.parametrize('options', [['--token', TOKEN], ['--username', 'student', '--password', 'correct horse']])
def test_a_script_is_warned_of_another_account_and_goes_on(workdir, fake_moodle, options):
    write_config(workdir, fake_moodle, token='an-older-token', userid=9)

    result = run_cli('--path', str(workdir), '--new-token', *options)

    assert result.returncode == 0, result.stdout + result.stderr
    assert WARNING in result.stdout + result.stderr
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['token'] == TOKEN
