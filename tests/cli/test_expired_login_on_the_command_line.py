"""After a login has expired, a run asks once in a terminal, and never without one."""

import json
import subprocess
import sys

import pytest

from moodle_dl import main
from moodle_dl.cli import moodle_wizard
from moodle_dl.failures import ExpiredLoginError
from tests.conftest import load_configured, make_opts, run_cli, write_config
from tests.fake_moodle import TOKEN, add_course_with_two_files

QUESTION = 'Log in again now?'


@pytest.fixture
def run(monkeypatch, workdir, fake_moodle, messenger):
    "Runs in a terminal where the user gives this answer to each question. Gives the questions."
    add_course_with_two_files(fake_moodle, b'%PDF-1.4 x')

    def run_with(answer: bool, password: str = 'correct horse', *flags: str) -> list[str]:
        questions, typed = [], ['student', password]
        config, _ = load_configured(
            workdir,
            fake_moodle,
            language='en',
            userid=7,
            version=2024100700,
            ntfy={'topic': 'x', 'server': messenger.url, 'send_error_msg': True},
        )
        monkeypatch.setattr(moodle_wizard, '_is_terminal', lambda: True)
        monkeypatch.setattr(moodle_wizard.Cutie, 'select', lambda options, selected_index: 0)
        monkeypatch.setattr(
            moodle_wizard.Cutie,
            'prompt_yes_or_no',
            lambda question, **_: questions.append(question) or answer,
        )
        monkeypatch.setattr('builtins.input', lambda _prompt: typed.pop(0))
        monkeypatch.setattr(moodle_wizard, 'getpass', lambda _prompt: typed.pop(0))
        main.run_main(config, make_opts(workdir, *flags))
        return questions

    return run_with


def saved_files(workdir) -> set[str]:
    return {path.name for path in workdir.rglob('*.pdf')}


@pytest.mark.parametrize('moment', ['core_enrol_get_users_courses', 'core_course_get_contents', 'stalled.pdf'])
def test_after_the_login_the_run_goes_on(run, workdir, fake_moodle, messenger, moment):
    fake_moodle.expires_before = moment

    questions = run(True)

    assert questions == [QUESTION]
    assert saved_files(workdir) == {'done.pdf', 'stalled.pdf'}
    assert not any('log in again' in str(message) for message in messenger.received)


def test_a_no_ends_the_run_and_tells_the_channels(run, workdir, fake_moodle, messenger):
    fake_moodle.expire_login()

    with pytest.raises(ExpiredLoginError):
        run(False)

    assert saved_files(workdir) == set()
    assert 'log in again' in str(messenger.received)


def test_a_login_that_expires_twice_is_asked_about_once(run, fake_moodle, monkeypatch):
    fake_moodle.expire_login()
    handle_login = fake_moodle._handle_login

    def give_a_token_that_expires(request):
        fake_moodle.expires_before = 'core_enrol_get_users_courses'
        return handle_login(request)

    monkeypatch.setattr(fake_moodle, '_handle_login', give_a_token_that_expires)

    with pytest.raises(ExpiredLoginError):
        run(True)


def test_leaving_the_login_sends_no_message(run, fake_moodle, messenger, monkeypatch):
    def leave(*_, **__):
        raise SystemExit(1)

    fake_moodle.expire_login()
    monkeypatch.setattr(moodle_wizard.MoodleWizard, 'interactively_acquire_token', leave)

    with pytest.raises(SystemExit):
        run(True)

    assert messenger.received == []


@pytest.mark.parametrize('moment', ['core_webservice_get_site_info', 'core_course_get_contents', 'stalled.pdf'])
def test_without_a_terminal_the_run_ends_with_the_way_to_log_in(workdir, fake_moodle, moment):
    add_course_with_two_files(fake_moodle, b'%PDF-1.4 x')
    write_config(workdir, fake_moodle)
    fake_moodle.expires_before = moment

    result = run_cli('--path', str(workdir))

    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert 'Your login has expired. Log in again with `moodle-dl --new-token`.' in output
    assert QUESTION not in output
    assert TOKEN not in output
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['token'] == TOKEN


@pytest.mark.parametrize('stdin', ['closed', 'empty'])
@pytest.mark.parametrize('is_output_a_terminal', [True, False])
def test_an_input_that_is_no_terminal_is_never_asked(workdir, fake_moodle, stdin, is_output_a_terminal):
    write_config(workdir, fake_moodle)
    fake_moodle.expire_login()
    program = (
        'import sys\n'
        + ('sys.stdin = None\n' if stdin == 'closed' else '')
        + (f'sys.stdout.isatty = lambda: {is_output_a_terminal}\n')
        + 'from moodle_dl.main import main; main()'
    )

    result = subprocess.run(
        [sys.executable, '-c', program, '--path', str(workdir)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 1
    assert QUESTION not in result.stdout + result.stderr
    assert 'Your login has expired.' in result.stdout + result.stderr
