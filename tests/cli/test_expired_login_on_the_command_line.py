"""After a login has expired, a run asks once in a terminal, and never without one."""

import contextlib
import json
import os
import subprocess
import sys
from contextlib import closing

import pytest
from werkzeug.utils import redirect

from moodle_dl import main
from moodle_dl.cli import moodle_wizard
from moodle_dl.failures import ExpiredLoginError, MovedMoodleError
from tests.conftest import load_configured, make_opts, run_cli, write_config
from tests.fake_moodle import TOKEN, add_course_with_two_files
from tests.moved_moodle import many_names

QUESTION = 'Log in again now? This question waits 2 minutes.'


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


@pytest.mark.parametrize('answer', [True, False])
def test_login_comes_before_the_command_of_the_user(run, workdir, fake_moodle, messenger, monkeypatch, answer):
    events = []
    monkeypatch.setattr(
        'moodle_dl.core.sync.run_post_sync_command',
        lambda _session, changes, _control: events.append((len(changes), len(messenger.received))),
    )
    log_in_again = moodle_wizard.MoodleWizard.log_in_again
    monkeypatch.setattr(
        moodle_wizard.MoodleWizard, 'log_in_again', lambda *args: events.append('question') or log_in_again(*args)
    )
    fake_moodle.expires_before = 'stalled.pdf'

    with contextlib.nullcontext() if answer else pytest.raises(ExpiredLoginError):
        run(answer, 'correct horse', '--max-parallel-downloads', '1')

    messages = [str(message) for message in messenger.received]
    if answer:
        assert events == ['question', (1, 1), (1, 2)]
        assert not any('log in again' in message for message in messages)
    else:
        assert events == ['question', (1, 2)]
        assert ['log in again' in message for message in messages] == [False, True]


@pytest.mark.parametrize('flags', [[], ['--log-responses']])
def test_a_no_ends_the_run_and_tells_the_channels_once(run, workdir, fake_moodle, messenger, flags):
    fake_moodle.expire_login()

    with pytest.raises(ExpiredLoginError):
        run(False, 'correct horse', *flags)

    assert saved_files(workdir) == set()
    assert ['log in again' in str(message) for message in messenger.received] == [True]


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
    assert 'Log in again now?' not in output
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
    assert 'Log in again now?' not in result.stdout + result.stderr
    assert 'Your login has expired.' in result.stdout + result.stderr


@pytest.mark.skipif(sys.platform != 'win32', reason='Only on Windows, isatty() is true for NUL')
@pytest.mark.parametrize('name', ['stdin', 'stdout'])
def test_the_device_nul_is_no_terminal(monkeypatch, name):
    with open('CONIN$', encoding='utf-8') as keys, open('CONOUT$', 'w', encoding='utf-8') as screen:
        monkeypatch.setattr(sys, 'stdin', keys)
        monkeypatch.setattr(sys, 'stdout', screen)
        is_console_a_terminal = moodle_wizard._is_terminal()
        with open(os.devnull, 'r+', encoding='utf-8') as nul:
            monkeypatch.setattr(sys, name, nul)
            is_nul_a_terminal = nul.isatty(), moodle_wizard._is_terminal()
        monkeypatch.undo()

    assert is_console_a_terminal
    assert is_nul_a_terminal == (True, False)


PROGRAM_IN_A_CONSOLE_THAT_NOBODY_SEES = """
import sys
from pathlib import Path
if sys.platform == 'win32':
    sys.stdin, sys.stdout = open('CONIN$'), open('CONOUT$', 'w', encoding='utf-8')
else:
    sys.stdout.isatty = lambda: True
from moodle_dl.cli import moodle_wizard
from moodle_dl.main import main

ask = moodle_wizard.Cutie.prompt_yes_or_no

def ask_and_note_the_answer(*args, **options):
    answer = ask(*args, **options)
    Path(sys.argv[-1], 'answer').write_text(repr(answer))
    return answer

moodle_wizard.Cutie.prompt_yes_or_no = ask_and_note_the_answer
moodle_wizard._MINUTES_TO_ANSWER = 0.001
main()
"""


def test_a_question_that_nobody_sees_ends_like_a_run_without_a_terminal(workdir, fake_moodle, messenger):
    write_config(
        workdir, fake_moodle, language='en', ntfy={'topic': 'x', 'server': messenger.url, 'send_error_msg': True}
    )
    fake_moodle.expire_login()
    command = [sys.executable, '-c', PROGRAM_IN_A_CONSOLE_THAT_NOBODY_SEES, '--path', str(workdir)]

    if sys.platform == 'win32':
        result = subprocess.run(command, creationflags=subprocess.CREATE_NO_WINDOW, timeout=120, check=False)
    else:
        keyboard, terminal = os.openpty()
        with closing(os.fdopen(keyboard, 'wb')), closing(os.fdopen(terminal, 'rb')) as stdin:
            result = subprocess.run(command, stdin=stdin, stdout=subprocess.DEVNULL, timeout=120, check=False)

    assert (workdir / 'answer').read_text() == 'None'
    assert result.returncode == 1
    assert 'log in again' in str(messenger.received)


@pytest.fixture
def moved_names(monkeypatch, workdir):
    "The saved address leads to the new one, which has the same Moodle."
    with many_names(monkeypatch) as names:
        old, new = (names.address(f'http://{name}.uni.example:{{http_port}}') for name in ('moodle', 'learn'))
        names.target_of = {old: new}
        names.add_moodle(old)
        add_course_with_two_files(names.add_moodle(new), b'%PDF-1.4 x')
        yield names


def run_moved(monkeypatch, workdir, names, answer):
    questions = []
    old, new = names.site_of.values()
    config, opts = load_configured(workdir, old, userid=7)
    typed = ['student', 'correct horse']
    monkeypatch.setattr(moodle_wizard, '_is_terminal', lambda: True)
    monkeypatch.setattr(moodle_wizard.Cutie, 'select', lambda options, selected_index: 0)
    monkeypatch.setattr(
        moodle_wizard.Cutie, 'prompt_yes_or_no', lambda question, **_: questions.append(question) or answer
    )
    monkeypatch.setattr('builtins.input', lambda _prompt: typed.pop(0))
    monkeypatch.setattr(moodle_wizard, 'getpass', lambda _prompt: typed.pop(0))
    main.run_main(config, opts)
    return questions, new


def test_after_a_move_the_login_confirms_the_address_and_the_run_goes_on(monkeypatch, workdir, moved_names, capsys):
    questions, new = run_moved(monkeypatch, workdir, moved_names, True)

    output = ''.join(capsys.readouterr())
    # Not whether it is another account. The test servers have no encryption, and no answer before was about this one.
    assert questions == [QUESTION, 'Continue?', 'Continue without encryption?']
    assert f'Your Moodle is now probably at {new.domain}. Nothing was sent there.' in output
    assert f'another address than the one you entered: {new.domain}' in output
    assert 'Your login has expired' not in output
    # The question does the same.
    assert 'moodle-dl --new-token' not in output.partition('another address')[0]
    assert saved_files(workdir) == {'done.pdf', 'stalled.pdf'}
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['moodle_domain'] == new.domain


def test_a_no_after_a_move_changes_nothing(monkeypatch, workdir, moved_names):
    with pytest.raises(MovedMoodleError):
        run_moved(monkeypatch, workdir, moved_names, False)

    old, new = moved_names.site_of.values()
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8'))['moodle_domain'] == old.domain
    assert new.requests == []


def test_a_run_without_a_terminal_ends_and_tells_the_channels(workdir, fake_moodle, messenger, https_moodle):
    fake_moodle.ws['core_webservice_get_site_info'] = lambda _form: redirect(https_moodle.base_url + 'x?token=a', 301)
    channel = {'topic': 'x', 'server': messenger.url, 'send_error_msg': True}
    write_config(workdir, fake_moodle, language='en', ntfy=channel)

    result = run_cli('--path', str(workdir))

    output = result.stdout + result.stderr
    message = str(messenger.received)
    assert result.returncode == 1
    assert f'Your Moodle is now probably at {https_moodle.domain}. Nothing was sent there.' in output
    assert '`moodle-dl --new-token`' in output
    assert https_moodle.domain in message
    assert 'Your Moodle has probably moved' in message
    assert 'token=a' not in output + message
    assert TOKEN not in output + message
    assert https_moodle.requests == []
