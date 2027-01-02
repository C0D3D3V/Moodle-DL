"""The command in post_sync_command: what it gets, when it runs, and that nothing it does harms the sync."""

import contextlib
import json
import logging
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import sentry_sdk

from moodle_dl.core import post_sync_command
from moodle_dl.core.post_sync_command import (
    build_list_of_changes,
    read_post_sync_command,
    run_post_sync_command,
    will_run_after_a_download,
)
from moodle_dl.core.run_control import RunControl, RunPhase
from moodle_dl.core.session import Session
from moodle_dl.core.sync import sync
from moodle_dl.downloader import program_run
from moodle_dl.downloader.program_run import ProgramRun
from moodle_dl.failures import CommandFailureKind, LoginNeededError, PostSyncCommandError
from moodle_dl.file_naming import FileNaming
from moodle_dl.types import Course
from tests.conftest import load_configured, run_cli, write_config
from tests.core.test_external_program import Child
from tests.core.test_moved_files import resource, set_course
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN, file_error, moodle_error
from tests.waiting import LIMIT_SECONDS, wait_until

READ_LIST = """
import json, os, sys, time
changes = json.load(sys.stdin.buffer)
with open({calls!r}, 'a', encoding='utf-8') as calls:
    record = {{'changes': changes, 'folder': os.getcwd(), 'arguments': sys.argv[1:], 'environment': dict(os.environ)}}
    calls.write(json.dumps(record) + '\\n')
"""


class Script:
    "A program of the user. It records what it gets, and then does what the test says."

    def __init__(self, folder):
        self._path = folder / 'my backup.py'
        self._calls_path = folder / 'calls.txt'

    def write(self, code='', arguments='', reads_list=True):
        start = READ_LIST.format(calls=str(self._calls_path)) if reads_list else 'import os, sys, time\n'
        self._path.write_text(start + code, encoding='utf-8')
        return f'"{sys.executable}" "{self._path}" {arguments}'.strip()

    @property
    def calls(self):
        if not self._calls_path.exists():
            return []
        return [json.loads(line) for line in self._calls_path.read_text(encoding='utf-8').splitlines()]

    @property
    def lists(self):
        return [
            [(change['state'], os.path.basename(change['path'])) for change in call['changes']['changes']]
            for call in self.calls
        ]


@pytest.fixture(autouse=True)
def patient_reader(monkeypatch):
    "On a busy computer the last lines can need more than a second."
    monkeypatch.setattr(program_run, '_SECONDS_FOR_LAST_OUTPUT', LIMIT_SECONDS)


@pytest.fixture
def script(tmp_path):
    return Script(tmp_path)


@pytest.fixture
def child(tmp_path):
    child = Child(tmp_path)
    yield child
    child.close()


class Channel:
    "A notification channel that remembers the order of what it got"

    CHANNEL = 'telegram'

    def __init__(self, on_changes=lambda: None):
        self.errors = []
        self._on_changes = on_changes

    def is_configured(self):
        return True

    def sends_error_reports(self):
        return True

    def notify_about_changes_in_moodle(self, _changes):
        self._on_changes()

    def notify_about_failed_downloads(self, _failed):
        pass

    def notify_about_error(self, error):
        self.errors.append(error)

    def report_failure(self, error):
        raise error


def run_sync(workdir, site, command=None, channel=None, control=None, **options):
    if command is not None:
        options['post_sync_command'] = command
    config, opts = load_configured(workdir, site, **options)
    return sync(Session(opts, config), control or RunControl(), [channel] if channel else [])


def run_command(workdir, site, command, control=None, is_left=lambda: False, changes=None):
    config, opts = load_configured(workdir, site, post_sync_command=command)
    if changes is None:
        changes = [course_with_files(workdir, 1)]
    return run_post_sync_command(Session(opts, config), changes, control or RunControl(), is_left)


def course_with_files(workdir, number_of_files):
    course = Course(101, 'Linear Algebra', naming=FileNaming(restricted=False))
    course.files = [
        SimpleNamespace(
            saved_to=str(workdir / f'Sheet {number} with a longer name than most.pdf'),
            new_file=None,
            modified=False,
            moved=False,
            deleted=False,
        )
        for number in range(number_of_files)
    ]
    return course


@pytest.fixture
def one_file(fake_moodle):
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 501, b'one', 'a.pdf')])
    return fake_moodle


def test_command_gets_all_kinds_of_changes_and_runs_only_after_changes(workdir, fake_moodle, script):
    command = script.write()
    files = {name: resource(fake_moodle, ord(name), b'one', f'{name}.pdf') for name in 'abc'}
    set_course(fake_moodle, Week_1=list(files.values()), Week_2=[])
    run_sync(workdir, fake_moodle, command)
    run_sync(workdir, fake_moodle, command)
    changed = resource(fake_moodle, ord('a'), b'one!', 'a.pdf', timemodified=1_700_000_999)
    set_course(fake_moodle, Week_1=[changed, resource(fake_moodle, ord('d'), b'four', 'd.pdf')], Week_2=[files['b']])

    run_sync(workdir, fake_moodle, command)

    first, second = script.calls
    course = workdir / 'Linear Algebra'
    described = {'id': 101, 'name': 'Linear Algebra'}
    assert sorted(script.lists[0]) == [('new', 'a.pdf'), ('new', 'b.pdf'), ('new', 'c.pdf')]
    assert first['changes']['version'] == 1
    assert first['changes']['folder'] == str(workdir)
    assert os.path.samefile(first['folder'], workdir)
    assert sorted(second['changes']['changes'], key=lambda change: change['path']) == sorted(
        [
            {'state': 'changed', 'course': described, 'path': str(course / 'Week 1' / 'a.pdf'),
             'old_copy': str(course / 'Week 1' / 'a_old.pdf')},
            {'state': 'deleted', 'course': described, 'path': str(course / 'Week 1' / 'c.pdf')},
            {'state': 'new', 'course': described, 'path': str(course / 'Week 1' / 'd.pdf')},
            {'state': 'moved', 'course': described, 'path': str(course / 'Week 2' / 'b.pdf'),
             'old_path': str(course / 'Week 1' / 'b.pdf')},
        ],
        key=lambda change: change['path'],
    )  # fmt: skip


def test_nothing_secret_and_no_name_from_moodle_is_on_the_command_line(workdir, fake_moodle, script):
    name = '-rf $(touch hacked) `id` ; & %PATH%.pdf'
    set_course(fake_moodle, Week_1=[resource(fake_moodle, 501, b'one', name)])

    run_sync(workdir, fake_moodle, script.write(arguments='--tag "two words"'))

    (call,) = script.calls
    assert call['arguments'] == ['--tag', 'two words']
    assert 'touch hacked' in call['changes']['changes'][0]['path']
    for secret in (TOKEN, PRIVATE_TOKEN, 'http://', 'https://'):
        assert secret not in json.dumps(call['changes'])
    for secret in (TOKEN, PRIVATE_TOKEN, 'hacked'):
        assert secret not in json.dumps([call['environment'], call['arguments']])


def test_names_with_any_characters_arrive(workdir, fake_moodle, script):
    course = course_with_files(workdir, 1)
    course.fullname = 'Übung \N{SNOWMAN} \N{GRINNING FACE}'
    course.files[0].saved_to = str(workdir / 'ü \udc80.pdf')

    result = run_command(workdir, fake_moodle, script.write(), changes=[course])

    assert result.failure is None
    (change,) = script.calls[0]['changes']['changes']
    assert change == {'state': 'new', 'course': {'id': 101, 'name': course.fullname}, 'path': course.files[0].saved_to}


def test_command_that_never_reads_a_long_list_does_not_block(workdir, fake_moodle, script):
    result = run_command(
        workdir, fake_moodle, script.write(reads_list=False), changes=[course_with_files(workdir, 20_000)]
    )

    assert result.failure is None


def test_entries_without_a_file_are_left_out(workdir, fake_moodle, script):
    course = course_with_files(workdir, 2)
    course.files[0].saved_to = ''
    config, _opts = load_configured(workdir, fake_moodle)

    assert len(build_list_of_changes(config, [course])['changes']) == 1

    course.files.pop()
    assert run_command(workdir, fake_moodle, script.write(), changes=[course]) is None
    assert script.calls == []


@pytest.mark.parametrize(
    'options', [{}, {'post_sync_command': ''}, {'post_sync_command': ' '}, {'post_sync_command': None}]
)
def test_without_a_command_nothing_runs(workdir, one_file, options):
    config, opts = load_configured(workdir, one_file, **options)
    phases = []

    sync(Session(opts, config), RunControl(phases.append), [])

    assert RunPhase.RUNNING_COMMAND not in phases
    assert will_run_after_a_download(Session(opts, config)) is None


def test_run_without_downloading_files_starts_no_command(workdir, one_file, script):
    write_config(workdir, one_file, post_sync_command=script.write())

    result = run_cli('--path', str(workdir), '--without-downloading-files')

    assert result.returncode == 0, result.stdout + result.stderr
    assert script.calls == []


def test_command_runs_after_the_news(workdir, one_file, script):
    calls_at_the_news = []

    run_sync(workdir, one_file, script.write(), Channel(lambda: calls_at_the_news.append(len(script.calls))))

    assert (calls_at_the_news, len(script.calls)) == ([0], 1)


def test_no_other_run_can_start_while_the_command_runs(workdir, one_file, script):
    code = f"""
from pathlib import Path
sys.path.insert(0, {str(Path(__file__).parents[2])!r})
from moodle_dl.file_lock import FileLock
sys.exit(0 if not FileLock(Path('running.lock')).try_acquire() else 7)
"""
    write_config(workdir, one_file, post_sync_command=script.write(code))

    result = run_cli('--path', str(workdir), '--verbose')

    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert 'The command my backup.py has run' in output


def test_command_runs_although_a_download_failed(workdir, one_file, script):
    set_course(one_file, Week_1=[resource(one_file, 1, b'one', 'a.pdf'), resource(one_file, 2, b'two', 'b.pdf')])
    one_file.file_errors['1002/mod_resource/content/1/b.pdf'] = file_error('nopermissions')

    failed = run_sync(workdir, one_file, script.write())

    assert len(failed) == 1
    assert script.lists == [[('new', 'a.pdf')]]


@pytest.mark.parametrize('ends_in_the_login', [False, True])
def test_expired_login_is_told_before_the_command_and_ends_the_run_after_it(
    workdir, one_file, script, ends_in_the_login
):
    set_course(one_file, Week_1=[resource(one_file, 1, b'one', 'a.pdf'), resource(one_file, 2, b'two', 'b.pdf')])

    one_file.file_errors['1002/mod_resource/content/1/b.pdf'] = file_error('invalidtoken')
    control = RunControl(
        lambda phase: (
            phase is RunPhase.DOWNLOADING
            and one_file.ws.update(core_webservice_get_site_info=moodle_error('invalidtoken', 'Expired'))
        )
    )

    config, opts = load_configured(workdir, one_file, post_sync_command=script.write())
    # The other file has to arrive before.
    opts.max_parallel_downloads = 1
    calls_when_told = []

    def ask_for_login(error):
        assert isinstance(error, LoginNeededError)
        calls_when_told.append(len(script.calls))
        if ends_in_the_login:
            sys.exit(1)

    with pytest.raises(SystemExit if ends_in_the_login else LoginNeededError):
        sync(Session(opts, config), control, [], ask_for_login)

    assert calls_when_told == [0]
    assert script.lists == [[('new', 'a.pdf')]]


@pytest.mark.parametrize('fails', [False, True])
def test_left_out_courses_are_told_before_the_command(workdir, one_file, script, monkeypatch, fails):
    calls_when_told = []

    def tell(*_args):
        calls_when_told.append(len(script.calls))
        if fails:
            raise sqlite3.OperationalError('disk I/O error')

    monkeypatch.setattr('moodle_dl.core.sync.tell_about_left_out_courses', tell)

    with pytest.raises(sqlite3.OperationalError) if fails else contextlib.nullcontext():
        run_sync(workdir, one_file, script.write())

    assert (calls_when_told, len(script.calls)) == ([0], 1)


def test_stop_during_the_download_does_not_stop_the_command(workdir, one_file, script):
    control = RunControl()
    control.start_download(SimpleNamespace(request_stop=lambda: None))
    control.request_stop()

    result = run_command(workdir, one_file, script.write(), control)

    assert (result.is_stopped, result.failure, len(script.calls)) == (False, None, 1)


def test_failed_command_changes_nothing_for_the_run(workdir, one_file, script, caplog):
    line = '\\x1b[31mfatal: no\\x07 repository https://me:hunter2secret@git.example/x'
    code = f"print('{line}', file=sys.stderr); sys.exit(3)"
    channel = Channel()

    failed = run_sync(workdir, one_file, script.write(code, '--password hunter3secret'), channel)
    run_sync(workdir, one_file, channel=channel)

    assert failed == []
    assert (workdir / 'Linear Algebra' / 'Week 1' / 'a.pdf').read_bytes() == b'one'
    (error,) = channel.errors
    assert (error.kind, error.name, error.exit_status) == (CommandFailureKind.EXIT_STATUS, 'my backup.py', 3)
    assert error.last_line == 'fatal: no repository https://[censored]@git.example/x'
    assert 'fatal' not in str(error)
    assert 'hunter3secret' not in str(error) + caplog.text
    (record,) = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert 'my backup.py' in record.getMessage()
    assert 'error 3' in record.getMessage()
    assert 'fatal: no repository' in caplog.text


def test_failed_command_is_told_in_the_terminal_and_the_exit_status_stays_0(workdir, one_file, script):
    code = "print('https://me:hunter2secret@git.example/x is gone'); sys.exit(3)"
    write_config(workdir, one_file, post_sync_command=script.write(code))

    result = run_cli('--path', str(workdir), '--verbose', '--log-to-file')

    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert 'the command my backup.py' in output
    assert 'is gone' in output
    assert 'hunter2secret' not in output + (workdir / 'MoodleDL.log').read_text(encoding='utf-8')


@pytest.mark.parametrize(
    ('command', 'kind'),
    [
        ('no-such-program-for-moodle-dl --password geheim', CommandFailureKind.NOT_FOUND),
        ('./no-such-program-for-moodle-dl', CommandFailureKind.NOT_FOUND),
        ('./notes.txt', CommandFailureKind.NOT_STARTED),
        ('sh "without an end', CommandFailureKind.WRONG_ENTRY),
        ('"" x', CommandFailureKind.WRONG_ENTRY),
        ('sh \0', CommandFailureKind.WRONG_ENTRY),
        (['sh', 'x'], CommandFailureKind.WRONG_ENTRY),
        (5, CommandFailureKind.WRONG_ENTRY),
        (True, CommandFailureKind.WRONG_ENTRY),
        ({}, CommandFailureKind.WRONG_ENTRY),
    ],
)
def test_command_that_can_not_run_is_told_once(workdir, one_file, command, kind):
    (workdir / 'notes.txt').write_text('no program')
    channel = Channel()

    failed = run_sync(workdir, one_file, command, channel)
    run_sync(workdir, one_file, command, channel)

    assert failed == []
    (error,) = channel.errors
    assert error.kind is kind
    assert 'post_sync_command' in str(error)
    assert 'geheim' not in str(error)


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no signals')
def test_command_that_something_else_ends(workdir, fake_moodle, script):
    result = run_command(workdir, fake_moodle, script.write('import signal; os.kill(os.getpid(), signal.SIGKILL)'))

    assert result.failure.kind is CommandFailureKind.KILLED


def test_unexpected_error_does_not_end_the_run(workdir, one_file, script, monkeypatch):
    def fail(*_args):
        raise OSError('no space left')

    monkeypatch.setattr(post_sync_command.tempfile, 'TemporaryFile', fail)
    channel = Channel()

    assert run_sync(workdir, one_file, script.write(), channel) == []

    (error,) = channel.errors
    assert error.kind is CommandFailureKind.NOT_STARTED


def test_command_that_hangs_is_ended_with_its_children_at_the_limit(workdir, fake_moodle, script, child, monkeypatch):
    # The clock only goes on when the child runs, so a slow computer changes nothing.
    monkeypatch.setattr(
        post_sync_command, 'time', SimpleNamespace(monotonic=lambda: 3600.0 if child.has_started() else 0.0)
    )
    code = child.start_code + f"print('still busy', flush=True); time.sleep({2 * LIMIT_SECONDS})"

    result = run_command(workdir, fake_moodle, script.write(code))

    assert result.failure.kind is CommandFailureKind.TIME_LIMIT
    child.assert_has_ended()


def test_stopped_command_ends_with_its_children_and_is_no_failure(workdir, fake_moodle, script, child):
    control, channel = RunControl(), Channel()
    code = child.start_code + f'time.sleep({2 * LIMIT_SECONDS})'
    results = []
    run = threading.Thread(
        target=lambda: results.append(run_command(workdir, fake_moodle, script.write(code), control)), daemon=True
    )

    run.start()
    wait_until(child.has_started)
    control.request_stop()
    run.join(LIMIT_SECONDS)

    (result,) = results
    assert (result.is_stopped, result.failure, channel.errors) == (True, None, [])
    child.assert_has_ended()


def test_command_does_not_start_when_nobody_waits_any_more(workdir, fake_moodle, script):
    result = run_command(workdir, fake_moodle, script.write(), is_left=lambda: True)

    assert result.is_stopped
    assert script.calls == []


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows sends Ctrl+C to all programs of the console')
def test_ctrl_c_ends_the_command_too(workdir, fake_moodle, script, child):
    handler_before = signal.signal(signal.SIGINT, signal.default_int_handler)
    threading.Thread(
        target=lambda: (wait_until(child.has_started), os.kill(os.getpid(), signal.SIGINT)), daemon=True
    ).start()
    try:
        with pytest.raises(KeyboardInterrupt):
            run_command(workdir, fake_moodle, script.write(child.start_code + f'time.sleep({2 * LIMIT_SECONDS})'))
    finally:
        signal.signal(signal.SIGINT, handler_before)

    child.assert_has_ended()


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows gives a program no chance to refuse')
def test_second_ctrl_c_ends_also_a_command_that_refuses_to_end(tmp_path):
    started = tmp_path / 'started'
    code = f"""
import signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
open({str(started)!r}, 'x').close()
time.sleep({2 * LIMIT_SECONDS})
"""
    processes = []

    class ImpatientProcess(subprocess.Popen):
        "Ctrl+C comes again while the program has its second to end."

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            processes.append(self)

        def wait(self, timeout=None):
            if timeout == program_run._SECONDS_TO_END:
                raise KeyboardInterrupt
            return super().wait(timeout)

    def interrupt(_process_id):
        if started.exists():
            raise KeyboardInterrupt

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(program_run.subprocess, 'Popen', ImpatientProcess)
        with pytest.raises(KeyboardInterrupt):
            ProgramRun('test', program_run.PROGRAM_LOG).run([sys.executable, '-c', code], str(tmp_path), interrupt)

    assert processes[0].wait(LIMIT_SECONDS) == -signal.SIGKILL


def test_secret_on_the_border_of_two_parts_of_a_line_is_censored(workdir, fake_moodle, script, caplog):
    caplog.set_level(logging.DEBUG)
    code = f"print('x' * 990 + {TOKEN!r} + 'y' * 1500); sys.exit(1)"

    result = run_command(workdir, fake_moodle, script.write(code))

    everything = caplog.text + result.failure.last_line
    assert 'x[censored]y' in everything
    assert TOKEN[:10] not in everything
    assert TOKEN[-10:] not in everything


@pytest.mark.parametrize('ending', ['ends with an error', 'is killed', 'does not start'])
def test_sentry_gets_nothing_of_the_command(workdir, fake_moodle, script, sentry, ending):
    sentry.connect()
    # Sentry sends the source lines around an error, so the texts must not stand here in one piece.
    output, argument, name = ('-'.join([word, 'secret']) for word in ('output', 'argument', 'name'))
    code = 'os.kill(os.getpid(), 9)' if ending == 'is killed' else 'sys.exit(3)'
    command = script.write(f'print({output!r}, flush=True); {code}', f'--password {argument}')
    if ending == 'does not start':
        (workdir / name).write_text('no program')
        command = f'./{name} {argument}'

    result = run_command(workdir, fake_moodle, command)
    logging.getLogger().error('Another error')

    assert result.failure is not None
    (event,) = sentry.events()
    assert event['logentry']['formatted'] == 'Another error'
    for foreign_text in (output, argument, name, str(workdir), ' '.join(['my', 'backup.py'])):
        assert foreign_text not in json.dumps(event)


def test_sentry_gets_no_command_line_with_an_error(sentry):
    sentry.connect()
    command_line = ['tool', '-'.join(['argument', 'secret'])]

    try:
        try:
            raise subprocess.TimeoutExpired(command_line, 1)
        except subprocess.TimeoutExpired:
            raise KeyboardInterrupt  # noqa: B904
    except KeyboardInterrupt as error:
        sentry_sdk.capture_exception(error)

    (event,) = sentry.events()
    assert [error['type'] for error in event['exception']['values']] == ['TimeoutExpired', 'KeyboardInterrupt']
    assert 'argument-secret' not in json.dumps(event)


def test_flood_of_output_neither_blocks_nor_fills_the_log(workdir, fake_moodle, script, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(post_sync_command, '_MAX_LOGGED_LINES', 50)
    code = "print('x' * 1_000_000); [print('line', number) for number in range(20_000)]; sys.exit(1)"

    result = run_command(workdir, fake_moodle, script.write(code))

    assert result.failure.last_line == 'line 19999'
    assert len([record for record in caplog.records if record.levelno == logging.DEBUG]) < 200
    assert 'is not logged' in caplog.text


def test_last_line_for_the_window_is_short_and_readable(workdir, fake_moodle, script):
    code = f"sys.stdout.buffer.write('<b>\\u202e{TOKEN}{'y' * 300}\\n  \\n\\u200e\\n'.encode()); sys.exit(1)"

    line = run_command(workdir, fake_moodle, script.write(code)).failure.last_line

    assert line.startswith('<b> ')
    assert line.endswith('y...')
    assert len(line) == 203
    assert TOKEN not in line


def test_command_never_waits_for_an_answer(workdir, fake_moodle, script):
    code = "print('rest:', repr(sys.stdin.read()), 'terminal:', sys.stdin.isatty()); sys.exit(1)"

    assert run_command(workdir, fake_moodle, script.write(code)).failure.last_line == "rest: '' terminal: False"


@pytest.mark.skipif(sys.platform != 'win32', reason='Only Windows has batch files')
def test_batch_file_runs(workdir, fake_moodle, tmp_path):
    batch_file = tmp_path / 'my backup.bat'
    batch_file.write_text('@echo off\r\necho %~1 > "%~dp0ran.txt"\r\n')

    result = run_command(workdir, fake_moodle, f'"{batch_file}" "two words"')

    assert (result.name, result.failure) == ('my backup.bat', None)
    assert (tmp_path / 'ran.txt').read_text().strip() == 'two words'


def test_path_that_starts_in_the_download_folder(workdir, fake_moodle):
    target = workdir / ('tool.bat' if sys.platform == 'win32' else 'tool.sh')
    target.write_text('@echo ran> ran.txt\r\n' if sys.platform == 'win32' else '#!/bin/sh\necho ran > ran.txt\n')
    target.chmod(0o700)

    result = run_command(workdir, fake_moodle, f'./{target.name}')

    assert result.failure is None
    assert (workdir / 'ran.txt').read_text().strip() == 'ran'


@pytest.mark.parametrize(
    ('command', 'name'),
    [
        ('sh "{folder}/save history.sh"', 'save history.sh'),
        ('sh save.sh', 'sh'),
        ('powershell -NoProfile -File "{folder}/Backup.PS1"', 'Backup.PS1'),
        ('/usr/bin/restic backup . --password-file geheim.txt', 'restic'),
        ('tool --password geheim.sh', 'tool'),
        ('"{folder}/{long}"', 'a' * 150 + '.sh'),
        ('"my\u202etool"', 'my tool'),
    ],
)
def test_name_of_the_command_shows_no_argument(workdir, fake_moodle, command, name):
    for script_name in ('save history.sh', 'Backup.PS1'):
        (workdir / script_name).touch()
    command = command.format(folder=workdir.as_posix(), long='a' * 150 + '.sh')
    config, _opts = load_configured(workdir, fake_moodle, post_sync_command=command)

    found = read_post_sync_command(config)

    assert found.name == name
    assert len(found.short_name) <= 40


def test_command_is_off_after_a_damaged_file_was_replaced(workdir, fake_moodle, script, caplog):
    config, _opts = load_configured(workdir, fake_moodle, post_sync_command=script.write())
    (workdir / 'config.json').write_text('{"post_sync_command": ')

    with config.in_one_write(may_replace_damaged_file=True):
        config.set_property('verbose', True)

    assert read_post_sync_command(config) is None
    assert 'post_sync_command' in caplog.text


def test_wrong_entry_is_named_before_no_download(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle, post_sync_command='sh "')

    assert will_run_after_a_download(Session(opts, config)) is None
    with pytest.raises(PostSyncCommandError):
        read_post_sync_command(config)
