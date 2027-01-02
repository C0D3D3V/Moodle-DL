"""Programs of external_file_downloaders: what they get, where their files end up, and that they always end."""

import asyncio
import contextlib
import json
import logging
import os
import socket
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from pytest_httpserver import HTTPServer

from moodle_dl.database import StateRecorder
from moodle_dl.downloader import external_program, program_run
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.external_program import ExternalProgram, ExternalProgramError, find_command
from moodle_dl.downloader.task import Task
from moodle_dl.file_naming import FileNaming
from moodle_dl.moodle.moodle_service import MoodleService
from tests.conftest import changed_files, load_configured, run_cli, sync, write_config
from tests.fake_moodle import TOKEN, resource_module, section
from tests.waiting import LIMIT_SECONDS, wait_until, wait_until_async

LOG = logging.getLogger()
NAMING = FileNaming(restricted=False)
PDF = b'%PDF-1.4 notes\n'
VIDEO = 'video' * 100
RECORD_CALL = f"""
import json, os, sys, time
with open({{calls!r}}, 'a', encoding='utf-8') as calls:
    calls.write(json.dumps(sys.argv[1:]) + '\\n')
def save(name, text={VIDEO!r}):
    os.makedirs(os.path.dirname(name) or '.', exist_ok=True)
    with open(name, 'w', encoding='utf-8') as file:
        file.write(text)
"""


@pytest.fixture
def program(tmp_path):
    "Writes a program that records its arguments, and returns the command that runs it."

    class Program:
        calls_path = tmp_path / 'calls.txt'

        def __call__(self, code, arguments='%U'):
            script = tmp_path / 'my program.py'
            script.write_text(RECORD_CALL.format(calls=str(self.calls_path)) + code, encoding='utf-8')
            return f'"{sys.executable}" "{script}" {arguments}'

        @property
        def calls(self):
            if not self.calls_path.exists():
                return []
            return [json.loads(line) for line in self.calls_path.read_text(encoding='utf-8').splitlines()]

    return Program()


@pytest.fixture
def recording_url():
    "A web page on another server than Moodle."
    with HTTPServer(host='127.0.0.1') as server:
        server.expect_request('/recording').respond_with_data('<html></html>', content_type='text/html')
        yield server.url_for('/recording')


def link_module(url, module_id=501, name='Recording', modname='url'):
    module = resource_module(module_id, name, url, name, 0, 1_700_000_000)
    module['modname'] = modname
    module['contents'][0]['type'] = 'url'
    return module


def set_modules(site, *modules):
    site.ws['core_enrol_get_users_courses'] = []
    site.add_course(101, 'Linear Algebra', [section(11, 'Week 1', list(modules))])


def configure(workdir, site, command, **options):
    options = {'download_linked_files': True, 'external_file_downloaders': {'127.0.0.1': command}, **options}
    return load_configured(workdir, site, **options)


def files_below(workdir):
    course = workdir / 'Linear Algebra'
    return sorted(path.relative_to(course / 'Week 1').as_posix() for path in course.rglob('*') if path.is_file())


def working_folders(workdir):
    return list(workdir.rglob('.moodle-dl-*'))


def test_file_of_the_program_ends_up_in_the_target_folder(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('meeting.mp4')", '--add-webcam %U'))

    _, failed = sync(config, opts)
    changes, _ = sync(config, opts)

    assert failed == []
    meeting = workdir / 'Linear Algebra' / 'Week 1' / 'meeting.mp4'
    assert meeting.read_text() == VIDEO
    assert working_folders(workdir) == []
    assert program.calls == [['--add-webcam', recording_url]]
    assert changed_files(changes) == []
    (stored,) = changed_files(StateRecorder(config, opts).get_stored_files())
    assert os.path.samefile(stored.saved_to, meeting)


def test_program_runs_with_the_event_loop_of_the_command_line(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    write_config(
        workdir,
        fake_moodle,
        download_linked_files=True,
        external_file_downloaders={'127.0.0.1': program("save('meeting.mp4')")},
    )

    result = run_cli('--path', str(workdir))

    assert result.returncode == 0, result.stdout + result.stderr
    assert 'meeting.mp4' in files_below(workdir)


def test_all_files_of_the_program_are_kept_and_the_largest_is_stored(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    code = "save('chat.txt', 'hello'); save('parts/1.mp4'); save('slides.pdf', 'slides')"
    config, opts = configure(workdir, fake_moodle, program(code))

    _, failed = sync(config, opts)

    assert failed == []
    assert {'chat.txt', 'parts/1.mp4', 'slides.pdf'} <= set(files_below(workdir))
    (stored,) = changed_files(StateRecorder(config, opts).get_stored_files())
    assert os.path.basename(stored.saved_to) == '1.mp4'


def test_files_of_the_student_are_not_overwritten(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    folder = workdir / 'Linear Algebra' / 'Week 1'
    (folder / 'parts').mkdir(parents=True)
    (folder / 'notes.txt').write_text('my notes')
    (folder / 'parts' / 'mine.txt').write_text('my part')
    config, opts = configure(workdir, fake_moodle, program("save('notes.txt'); save('parts/1.mp4')"))

    _, failed = sync(config, opts)

    assert failed == []
    assert (folder / 'notes.txt').read_text() == 'my notes'
    assert (folder / 'notes_01.txt').read_text() == VIDEO
    assert [path.name for path in (folder / 'parts').iterdir()] == ['mine.txt']
    assert (folder / 'parts_01' / '1.mp4').read_text() == VIDEO


def test_program_without_a_file_is_done_with_a_warning(workdir, fake_moodle, program, recording_url, caplog):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program(''))

    _, failed = sync(config, opts)
    sync(config, opts)

    assert failed == []
    assert len(program.calls) == 1
    assert 'left no file' in caplog.text


@pytest.mark.parametrize(
    'query',
    ['?a=1 --output=/tmp/x', '?a="b" "c', "?a='b' 'c", '?a=$(id)`id`;id&id|id', '?a=\\" -x', '?a=%PATH%^&%U'],
)
def test_address_stays_one_argument(workdir, fake_moodle, program, recording_url, query):
    set_modules(fake_moodle, link_module(recording_url + query))
    config, opts = configure(workdir, fake_moodle, program("save('meeting.mp4')", '-v --url=%U "last one"'))

    _, failed = sync(config, opts)

    assert failed == []
    assert program.calls == [['-v', f'--url={recording_url}{query}', 'last one']]


@pytest.mark.parametrize(
    'url', ['-o/tmp/x', '--exec=id https://a.invalid', ' -x', 'file:///etc/passwd', 'ftp://a.invalid/b', 'concat:a', '']
)
def test_only_web_addresses_reach_a_program(url):
    with pytest.raises(ExternalProgramError, match='Only http and https'):
        ExternalProgram(f'"{sys.executable}" %U', url, NAMING, LOG)


@pytest.mark.parametrize(
    ('command', 'message'),
    [
        ('no-such-program-for-moodle-dl %U', "'no-such-program-for-moodle-dl' was not found"),
        (f'"{sys.executable}"', 'the argument %U'),
        ('%U', 'the argument %U'),
        ('"bbb-dl %U', 'is not valid'),
    ],
)
def test_wrong_command_names_the_option_and_the_run_goes_on(workdir, fake_moodle, recording_url, command, message):
    notes_url = fake_moodle.add_file('42/mod_resource/content/1/notes.pdf', PDF)
    set_modules(
        fake_moodle, link_module(recording_url), resource_module(502, 'Notes', notes_url, 'notes.pdf', len(PDF), 1)
    )
    config, opts = configure(workdir, fake_moodle, command)

    _, (failed,) = sync(config, opts)

    error = failed.status.get_error_text()
    assert files_below(workdir) == ['notes.pdf']
    assert message in error
    assert 'external_file_downloaders' in error


@pytest.mark.parametrize('wrong_entry', [['tool', '%U'], 5, None, 'no-such-program-for-moodle-dl %U'])
def test_wrong_entry_fails_only_its_links_until_it_is_corrected(
    workdir, fake_moodle, program, recording_url, wrong_entry
):
    command = program("save('meeting.mp4')")
    with HTTPServer(host='localhost') as other_server:
        other_server.expect_request('/other').respond_with_data('<html></html>', content_type='text/html')
        other_url = other_server.url_for('/other')
        set_modules(fake_moodle, link_module(recording_url), link_module(other_url, 502, 'Other'))
        config, opts = configure(
            workdir,
            fake_moodle,
            command,
            external_file_downloaders={'127.0.0.1': command, 'localhost': wrong_entry},
        )

        _, first_failed = sync(config, opts)
        config.set_property('external_file_downloaders', {'127.0.0.1': command, 'localhost': command})
        _, second_failed = sync(config, opts)

    assert [task.file.module_name for task in first_failed] == ['Other']
    assert 'external_file_downloaders' in first_failed[0].status.get_error_text()
    assert second_failed == []
    assert program.calls == [[recording_url], [other_url]]


def test_option_of_the_wrong_type_fails_each_link(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, '', external_file_downloaders=['tool %U'])

    _, failed = sync(config, opts)
    config.set_property('external_file_downloaders', {'127.0.0.1': program("save('meeting.mp4')")})
    _, failed_after_correction = sync(config, opts)

    assert 'must be an object' in failed[0].status.get_error_text()
    assert failed_after_correction == []
    assert 'meeting.mp4' in files_below(workdir)


@pytest.mark.parametrize('commands', [None, {}, {'a.invalid': ''}, {'b.invalid': 'tool %U'}])
def test_host_without_a_program(commands):
    assert find_command(commands, 'a.invalid') is None


def test_host_in_capital_letters_is_found():
    assert find_command({'BBB.Example.org': 'tool %U'}, 'bbb.example.org') == 'tool %U'


def test_failing_program_leaves_nothing_and_its_output_is_logged(workdir, fake_moodle, program, recording_url, caplog):
    set_modules(fake_moodle, link_module(recording_url))
    code = "save('half.mp4'); print('\\x1b[31mno such\\x07 meeting', file=sys.stderr); sys.exit(3)"
    config, opts = configure(workdir, fake_moodle, program(code))

    _, (failed,) = sync(config, opts)
    sync(config, opts)

    assert 'failed with exit status 3' in failed.status.get_error_text()
    assert 'meeting' not in failed.status.get_error_text()
    assert 'no such meeting' in caplog.text
    assert files_below(workdir) == []
    assert working_folders(workdir) == []
    assert len(program.calls) == 2


def test_page_that_needs_the_token_is_not_given_to_a_program(workdir, fake_moodle, program):
    url = fake_moodle.add_file('42/mod_test/content/1/index', b'<html></html>', 'text/html')
    set_modules(fake_moodle, link_module(url, modname='index_mod-test'))
    config, opts = configure(workdir, fake_moodle, program("save('page.html')"))

    sync(config, opts)

    assert fake_moodle.downloads != []
    assert TOKEN not in str(program.calls)
    assert program.calls == []


def test_page_that_needs_cookies_is_not_given_to_a_program(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url, modname='url'))
    config, opts = configure(workdir, fake_moodle, program("save('page.html')"), download_also_with_cookie=True)
    (workdir / 'Cookies.txt').write_text('# Netscape HTTP Cookie File\n', encoding='utf-8')
    database = StateRecorder(config, opts)
    changes = asyncio.run(MoodleService(config, opts).fetch_state(database))
    for file in changed_files(changes):
        file.module_modname = 'cookie_mod-description-url'

    asyncio.run(DownloadService(changes, config, opts, database).run())

    assert files_below(workdir) != []
    assert program.calls == []


async def run_and_list_files(command, folder, thread_pool, is_skipped=lambda: False):
    async with ExternalProgram(command, 'https://a.invalid/', NAMING, LOG).run_in_new_folder(
        str(folder), thread_pool, is_skipped
    ) as result:
        names = sorted(os.listdir(result.folder))
        for name in names:
            os.replace(os.path.join(result.folder, name), folder / f'kept {name}')
        return names


def run_program(command, folder, is_skipped=lambda: False):
    with ThreadPoolExecutor(max_workers=1) as thread_pool:
        return asyncio.run(run_and_list_files(command, folder, thread_pool, is_skipped))


@pytest.fixture
def output(caplog):
    "Gives the lines a program has written."
    caplog.set_level(logging.DEBUG)

    def lines():
        return [record.args[1] for record in caplog.records if record.levelname == 'DEBUG' and record.msg == '%s: %s']

    return lines


def test_sentry_gets_neither_the_command_line_nor_the_output(workdir, fake_moodle, program, recording_url, sentry):
    # Sentry sends the source lines around an error, so the texts must not stand here in one piece.
    output, argument, key = ('-'.join([word, 'secret']) for word in ('output', 'argument', 'key'))
    link = link_module(f'{recording_url}?key={key}')
    fake_moodle.add_course(101, 'Algebra', [section(11, 'Week 1', [link])])
    command = program(f'print({output!r}); sys.exit(3)', f'--password {argument} %U')
    config, opts = load_configured(
        workdir,
        fake_moodle,
        external_file_downloaders={'127.0.0.1': command},
        download_linked_files=True,
    )
    sentry.connect()

    sync(config, opts)
    logging.getLogger().error('Another error')

    assert len(program.calls) == 1
    events = json.dumps(sentry.events())
    assert 'Another error' in events
    for foreign_text in (output, argument, key, ' '.join(['my', 'program.py'])):
        assert foreign_text not in events


def test_long_output_does_not_block(tmp_path, program, output):
    code = """
for number in range(20_000):
    print('error', number, file=sys.stderr)
sys.stdout.write('x' * 1_000_000)
for percent in range(3):
    sys.stdout.write(f'\\r{percent} %')
"""

    run_program(program(code), tmp_path)

    lines = output()
    assert 'error 19999' in lines
    assert lines[-2:] == ['1 %', '2 %']
    assert max(len(line) for line in lines) <= 1000


START_CHILD = """
import subprocess
code = (
    "import socket, sys, time; connection = socket.create_connection(('127.0.0.1', int(sys.argv[1])));"
    "open(sys.argv[2], 'x').close(); time.sleep(300)"
)
subprocess.Popen([sys.executable, '-c', code, '{port}', {started!r}])
while not os.path.exists({started!r}):
    time.sleep(0.01)
"""


class Child:
    "A program that is started by the program. The system closes its connection when it ends, however it ends."

    def __init__(self, folder):
        self._listener = socket.create_server(('127.0.0.1', 0))
        self._listener.settimeout(LIMIT_SECONDS)
        self._started = folder / 'child has started'
        self.start_code = START_CHILD.format(port=self._listener.getsockname()[1], started=str(self._started))

    def has_started(self):
        return self._started.exists()

    def assert_has_ended(self):
        connection, _ = self._listener.accept()
        with connection:
            connection.settimeout(LIMIT_SECONDS)
            # Windows can tell the end of a killed program as an error.
            with contextlib.suppress(ConnectionResetError):
                assert connection.recv(1) == b''

    def close(self):
        self._listener.close()


@pytest.fixture
def child(tmp_path):
    child = Child(tmp_path)
    yield child
    child.close()


@pytest.fixture
def started(tmp_path):
    "The program creates this file when it runs."
    return tmp_path / 'started'


def test_process_that_the_program_leaves_behind_is_ended(tmp_path, program, child):
    run_program(program(child.start_code), tmp_path)

    child.assert_has_ended()


def test_stopped_program_ends_with_its_children(tmp_path, program, child):
    code = child.start_code + 'time.sleep(60)'

    with pytest.raises(RuntimeError, match='skipped'):
        run_program(program(code), tmp_path, is_skipped=child.has_started)

    child.assert_has_ended()
    assert working_folders(tmp_path) == []


@pytest.mark.skipif(sys.platform == 'win32', reason='taskkill gives a program no chance to refuse')
def test_program_that_ignores_the_request_to_end_is_killed(tmp_path, program, started):
    ended_by_itself = tmp_path / 'ended by itself'
    code = f"""
import signal
signal.signal(signal.SIGTERM, signal.SIG_IGN)
save({str(started)!r})
time.sleep({LIMIT_SECONDS})
save({str(ended_by_itself)!r})
"""

    with pytest.raises(RuntimeError, match='skipped'):
        run_program(program(code), tmp_path, is_skipped=started.exists)

    assert not ended_by_itself.exists()


def test_silent_program_is_named_again_and_again(tmp_path, program, monkeypatch, caplog):
    monkeypatch.setattr(external_program, '_SECONDS_BETWEEN_SILENCE_WARNINGS', 0.3)

    def is_warned_twice():
        return caplog.text.count('still runs') >= 2

    code = f"open({str(tmp_path / 'pid')!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    with pytest.raises(RuntimeError, match='skipped'):
        run_program(program(code), tmp_path, is_skipped=is_warned_twice)

    # On Windows the Python of a virtual environment starts another process.
    if sys.platform != 'win32':
        assert f'end the process {(tmp_path / "pid").read_text()}' in caplog.text


@pytest.mark.parametrize('sign', ['output', 'file'])
def test_program_with_signs_of_life_is_not_called_silent(tmp_path, program, output, monkeypatch, caplog, sign):
    seconds = 0
    signs = 4
    monkeypatch.setattr(external_program, 'time', SimpleNamespace(monotonic=lambda: seconds, sleep=time.sleep))
    code = f"""
for number in range({signs}):
    {"print('sign', number, flush=True)" if sign == 'output' else "save(f'sign {number}')"}
    while not os.path.exists(f'../go on {{number}}'):
        time.sleep(0.01)
"""

    def is_there(number):
        return f'sign {number}' in output() if sign == 'output' else any(tmp_path.rglob(f'sign {number}'))

    def let_time_pass_after_each_sign():
        nonlocal seconds
        number = seconds // 400
        if number < signs and is_there(number):
            # Less than the 600 seconds after which a silent program is named
            seconds += 400
            (tmp_path / f'go on {number}').touch()
        return False

    run_program(program(code), tmp_path, is_skipped=let_time_pass_after_each_sign)

    assert seconds == signs * 400
    assert 'still runs' not in caplog.text


def test_start_of_a_program_is_reported(tmp_path, program, caplog):
    caplog.set_level(logging.INFO)

    run_program(program(''), tmp_path)

    assert 'Starting the external program' in caplog.text


def test_programs_share_the_threads_of_the_pool(tmp_path, program, monkeypatch):
    command = program("save('done')")
    threads = []
    is_running = program_run._is_running

    def remember_thread(process):
        threads.append(threading.current_thread())
        return is_running(process)

    monkeypatch.setattr(program_run, '_is_running', remember_thread)

    async def run_two(thread_pool):
        return await asyncio.gather(*(run_and_list_files(command, tmp_path, thread_pool) for _ in range(2)))

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='slot of a download') as thread_pool:
        assert asyncio.run(run_two(thread_pool)) == [['done'], ['done']]

    (thread,) = set(threads)
    assert thread.name.startswith('slot of a download')


def test_cancelled_program_that_waits_for_a_thread_never_starts(tmp_path, program):
    is_free, has_asked_for_a_thread = threading.Event(), threading.Event()

    class ThreadPool(ThreadPoolExecutor):
        def submit(self, *args):
            job = super().submit(*args)
            has_asked_for_a_thread.set()
            return job

    async def cancel_while_waiting(thread_pool):
        thread_pool.submit(is_free.wait)
        has_asked_for_a_thread.clear()
        waiting = asyncio.create_task(run_and_list_files(program(''), tmp_path, thread_pool))
        await wait_until_async(has_asked_for_a_thread.is_set)
        waiting.cancel()
        await asyncio.wait({waiting}, timeout=LIMIT_SECONDS)
        assert waiting.cancelled()

    with ThreadPool(max_workers=1) as thread_pool:
        try:
            asyncio.run(cancel_while_waiting(thread_pool))
        finally:
            is_free.set()

    assert program.calls == []
    assert working_folders(tmp_path) == []


@pytest.mark.skipif(sys.platform == 'win32', reason='Links need a special right on Windows')
def test_links_of_the_program_are_kept_but_not_stored(workdir, fake_moodle, program, recording_url, tmp_path):
    outside = tmp_path / 'outside.mp4'
    outside.write_text(VIDEO * 10)
    os.utime(outside, (1, 1))
    set_modules(fake_moodle, link_module(recording_url))
    code = f"save('video.mp4'); os.symlink('video.mp4', 'latest.mp4'); os.symlink({str(outside)!r}, 'big.mp4')"
    config, opts = configure(workdir, fake_moodle, program(code))

    _, failed = sync(config, opts)

    assert failed == []
    assert {'big.mp4', 'latest.mp4', 'video.mp4'} <= set(files_below(workdir))
    assert outside.stat().st_mtime == 1
    (stored,) = changed_files(StateRecorder(config, opts).get_stored_files())
    assert os.path.basename(stored.saved_to) == 'video.mp4'


@pytest.mark.skipif(sys.platform == 'win32', reason='Links need a special right on Windows')
def test_link_of_the_program_to_another_folder_is_removed(
    workdir, fake_moodle, program, recording_url, tmp_path, caplog
):
    outside = tmp_path / 'outside'
    outside.mkdir()
    code = f"""
save('video.mp4')
save('repo/real/a')
os.symlink({str(outside)!r}, 'Folder')
os.symlink({str(outside)!r}, 'repo/sub')
os.symlink('../../..', 'repo/up')
os.symlink({str(tmp_path / 'missing')!r}, 'later')
os.symlink('real', 'repo/inside')
"""
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program(code))

    _, failed = sync(config, opts)

    assert failed == []
    folder = workdir / 'Linear Algebra' / 'Week 1'
    links = [path.relative_to(folder).as_posix() for path in folder.rglob('*') if path.is_symlink()]
    assert links == ['repo/inside']
    assert (folder / 'repo' / 'inside' / 'a').read_text() == VIDEO
    assert sum('Removed the link' in message for message in caplog.messages) == 4
    assert outside.is_dir()


@pytest.mark.skipif(sys.platform == 'win32', reason='Links need a special right on Windows')
def test_link_of_the_student_to_a_missing_drive_is_not_replaced(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    folder = workdir / 'Linear Algebra' / 'Week 1'
    folder.mkdir(parents=True)
    (folder / 'meeting.mp4').symlink_to(workdir / 'drive' / 'meeting.mp4')
    config, opts = configure(workdir, fake_moodle, program("save('meeting.mp4')"))

    sync(config, opts)

    assert (folder / 'meeting.mp4').is_symlink()
    assert (folder / 'meeting_01.mp4').read_text() == VIDEO


def test_names_without_an_extension_stay(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('README'); save('.hidden')"))

    sync(config, opts)

    assert {'README', '.hidden'} <= set(files_below(workdir))


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows protects files, not folders')
def test_read_only_folder_does_not_cost_the_result(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    code = "save('a/small.txt', 'x'); save('parts/1.mp4'); save('top.txt', 'x'); os.chmod('parts', 0o500)"
    config, opts = configure(workdir, fake_moodle, program(code))

    _, failed = sync(config, opts)
    sync(config, opts)

    assert failed == []
    assert {'a/small.txt', 'parts/1.mp4', 'top.txt'} <= set(files_below(workdir))
    assert len(program.calls) == 1
    assert working_folders(workdir) == []


@pytest.fixture
def blocked_names(monkeypatch):
    "Files with these names can not be moved, as if another program had them open on Windows."
    names = set()
    rename = os.rename

    def rename_if_free(source, target, **options):
        if os.path.basename(source) in names:
            raise PermissionError(13, 'The file is in use')
        rename(source, target, **options)

    monkeypatch.setattr(os, 'rename', rename_if_free)
    return names


def test_part_that_can_not_be_moved_stays_and_is_still_stored(
    workdir, fake_moodle, program, recording_url, blocked_names, caplog, monkeypatch
):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('chat.txt', 'x'); save('parts/1.mp4')"))
    blocked_names.add('parts')
    monkeypatch.setattr(Task, 'SECONDS_BETWEEN_MOVES', (0.01, 0.01))

    _, failed = sync(config, opts)
    sync(config, opts)

    assert failed == []
    assert len(program.calls) == 1
    assert 'chat.txt' in files_below(workdir)
    (folder,) = working_folders(workdir)
    assert "'parts' could not be moved" in caplog.text
    (stored,) = changed_files(StateRecorder(config, opts).get_stored_files())
    assert os.path.samefile(stored.saved_to, folder / 'parts' / '1.mp4')


def test_part_that_is_in_use_for_a_moment_is_moved_later(
    workdir, fake_moodle, program, recording_url, blocked_names, monkeypatch
):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('chat.txt', 'x'); save('parts/1.mp4')"))
    blocked_names.add('parts')
    sleep = asyncio.sleep

    async def release_while_waiting(seconds):
        blocked_names.clear()
        await sleep(seconds)

    monkeypatch.setattr('moodle_dl.downloader.task.asyncio.sleep', release_while_waiting)

    _, failed = sync(config, opts)

    assert failed == []
    assert 'parts/1.mp4' in files_below(workdir)
    assert working_folders(workdir) == []


def test_cancel_while_a_part_is_in_use_leaves_nothing(
    workdir, fake_moodle, program, recording_url, blocked_names, caplog
):
    caplog.set_level(logging.DEBUG)
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('a/1.txt'); save('b.txt'); save('parts/1.mp4')"))
    blocked_names.add('parts')

    async def cancel_while_moving():
        database = StateRecorder(config, opts)
        changes = await MoodleService(config, opts).fetch_state(database)
        download = asyncio.create_task(DownloadService(changes, config, opts, database).run())
        await asyncio.to_thread(wait_until, lambda: 'can not be moved' in caplog.text)
        download.cancel()

    asyncio.run(cancel_while_moving())

    assert files_below(workdir) == []
    assert list((workdir / 'Linear Algebra' / 'Week 1').iterdir()) == []


@pytest.mark.parametrize('ending', ['fails', 'skipped', 'cancelled'])
def test_old_recording_keeps_its_name_if_the_new_one_does_not_arrive(
    workdir, fake_moodle, program, recording_url, started, ending
):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('meeting.mp4')"))
    sync(config, opts)
    files_before = files_below(workdir)
    changed_link = link_module(recording_url + '?version=2')
    changed_link['contents'][0]['timemodified'] += 100
    set_modules(fake_moodle, changed_link)
    program(
        f"save('meeting.mp4', 'new'); save({str(started)!r}); "
        + ('sys.exit(1)' if ending == 'fails' else 'time.sleep(60)')
    )

    async def run():
        database = StateRecorder(config, opts)
        changes = await MoodleService(config, opts).fetch_state(database)
        service = DownloadService(changes, config, opts, database)
        download = asyncio.create_task(service.run())
        await asyncio.to_thread(wait_until, started.exists)
        if ending == 'skipped':
            service.all_tasks[0].request_skip()
        if ending == 'cancelled':
            download.cancel()
        else:
            await download

    asyncio.run(run())

    assert len(program.calls) == 2
    assert files_below(workdir) == files_before
    assert (workdir / 'Linear Algebra' / 'Week 1' / 'meeting.mp4').read_text() == VIDEO
    (stored,) = changed_files(StateRecorder(config, opts).get_stored_files())
    assert os.path.basename(stored.saved_to) == 'meeting.mp4'


def test_token_in_the_output_of_a_program_is_censored(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    command = program(f"print('got {TOKEN}'); sys.exit(1)")
    write_config(workdir, fake_moodle, download_linked_files=True, external_file_downloaders={'127.0.0.1': command})

    result = run_cli('--path', str(workdir), '--verbose')

    output = result.stdout + result.stderr
    assert 'got [censored]' in output
    assert TOKEN not in output


def test_read_only_files_of_a_failed_program_are_deleted(tmp_path, program, monkeypatch):
    code = "save('a/b.mp4'); os.chmod('a/b.mp4', 0o400); os.chmod('a', 0o500); sys.exit(1)"
    threads = []
    rmtree = external_program.shutil.rmtree

    def remember_thread(folder):
        threads.append(threading.current_thread())
        rmtree(folder)

    monkeypatch.setattr(external_program.shutil, 'rmtree', remember_thread)

    with pytest.raises(ExternalProgramError):
        run_program(program(code), tmp_path)

    assert working_folders(tmp_path) == []
    assert threads != []
    assert threading.main_thread() not in threads


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no such modes')
@pytest.mark.parametrize(
    'code',
    [
        "save('a/x'); os.link({file!r}, 'a/b'); os.chmod('a', 0o500)",
        "save('a/x'); os.symlink({file!r}, 'a/b'); os.symlink({folder!r}, 'a/c'); os.chmod('a', 0o500)",
        "os.rmdir(os.getcwd()); os.symlink({folder!r}, folder)",
    ],
    ids=['hard link', 'symbolic links', 'folder replaced'],
)
def test_nothing_outside_the_working_folder_is_changed(tmp_path, program, code):
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'folder').mkdir(mode=0o500)
    file = outside / 'file'
    file.write_text('x')
    file.chmod(0o440)
    outside.chmod(0o550)
    code = code.format(file=str(file), folder=str(outside))
    try:
        with pytest.raises(ExternalProgramError):
            run_program(program(f'folder = os.getcwd(); {code}; sys.exit(1)'), tmp_path)

        assert file.read_text() == 'x'
        assert file.stat().st_mode & 0o777 == 0o440
        assert outside.stat().st_mode & 0o777 == 0o550
        assert (outside / 'folder').stat().st_mode & 0o777 == 0o500
    finally:
        outside.chmod(0o750)


@pytest.mark.skipif(sys.platform == 'win32', reason='Links need a special right on Windows')
def test_files_behind_a_link_that_replaced_the_folder_are_not_moved(
    workdir, fake_moodle, program, recording_url, tmp_path, caplog
):
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'mine.mp4').write_text(VIDEO)
    set_modules(fake_moodle, link_module(recording_url))
    code = f"folder = os.getcwd(); os.rmdir(folder); os.symlink({str(outside)!r}, folder)"
    config, opts = configure(workdir, fake_moodle, program(code))

    _, failed = sync(config, opts)

    assert failed == []
    assert (outside / 'mine.mp4').read_text() == VIDEO
    assert 'mine.mp4' not in files_below(workdir)
    (warning,) = [record for record in caplog.records if record.levelname == 'WARNING']
    assert 'replaced its working folder with a link' in warning.getMessage()


@pytest.mark.skipif(
    not sys.platform.startswith('linux'), reason='Only Linux allows this name in the folder of the test'
)
@pytest.mark.parametrize(('restricted', 'ellipsis'), [(False, '\u2026'), (True, '...')])
def test_long_name_that_is_no_valid_unicode_is_cut_like_all_names(
    workdir, fake_moodle, program, recording_url, restricted, ellipsis
):
    set_modules(fake_moodle, link_module(recording_url))
    code = program(r"save('v' * 248 + '\udcfc\udcfc.mp4')")
    config, opts = configure(workdir, fake_moodle, code, restricted_filenames=restricted)

    sync(config, opts)

    (stored,) = changed_files(StateRecorder(config, opts).get_stored_files())
    assert stored.saved_to.endswith(f'v{ellipsis}.mp4')


@pytest.mark.skipif(sys.platform == 'darwin', reason='macOS refuses such names')
@pytest.mark.parametrize(
    ('path', 'saved_as'),
    [
        (r'Pr\udcfcfung.mp4', 'Prüfung.mp4'),
        (r'\udcdcbung/Pr\udcfcfung.mp4', 'Übung/Prüfung.mp4'),
        pytest.param(
            'v' * 248 + r'\udcfc\udcfc.mp4',
            None,
            marks=pytest.mark.skipif(sys.platform == 'win32', reason='The whole path would be too long'),
        ),
    ],
    ids=['file', 'folder', 'long'],
)
def test_name_that_is_no_valid_unicode_does_not_cost_the_result(
    workdir, fake_moodle, program, recording_url, path, saved_as
):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program(f"save('{path}')"))

    _, failed = sync(config, opts)
    sync(config, opts)

    assert failed == []
    assert len(program.calls) == 1
    (stored,) = changed_files(StateRecorder(config, opts).get_stored_files())
    with open(stored.saved_to, encoding='utf-8') as file:
        assert file.read() == VIDEO
    if saved_as is not None:
        assert saved_as in files_below(workdir)
    assert working_folders(workdir) == []


def test_result_that_can_not_be_read_for_a_moment_is_kept(workdir, fake_moodle, program, recording_url, monkeypatch):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('meeting.mp4')"))
    find_result = external_program._find_result
    errors = [OSError('The network is down')]

    def fail_once(*args):
        if errors:
            raise errors.pop()
        return find_result(*args)

    monkeypatch.setattr(external_program, '_find_result', fail_once)

    _, failed = sync(config, opts)

    assert failed == []
    assert 'meeting.mp4' in files_below(workdir)


@pytest.mark.skipif(sys.platform == 'darwin', reason='macOS refuses such names')
def test_renamed_file_does_not_replace_one_with_the_valid_name(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    code = r"save('Pr\udcfcfung.txt', 'invalid'); save('Pr\u00fcfung.txt', 'valid')"
    config, opts = configure(workdir, fake_moodle, program(code))

    sync(config, opts)

    folder = workdir / 'Linear Algebra' / 'Week 1'
    assert (folder / 'Prüfung.txt').read_text() == 'valid'
    assert (folder / 'Prüfung_01.txt').read_text() == 'invalid'


@pytest.mark.skipif(sys.platform == 'darwin', reason='macOS refuses such names')
def test_file_with_an_invalid_name_that_can_not_be_renamed_is_kept(
    workdir, fake_moodle, program, recording_url, monkeypatch, caplog
):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program(r"save('Pr\udcfcfung.mp4'); save('chat.txt', 'x')"))
    rename = os.rename

    def refuse_valid_name(source, target):
        if os.path.basename(target) == 'Prüfung.mp4':
            raise PermissionError(13, 'Refused')
        rename(source, target)

    monkeypatch.setattr(os, 'rename', refuse_valid_name)

    _, failed = sync(config, opts)

    assert failed == []
    assert 'can not be renamed' in caplog.text
    assert {'chat.txt', 'Pr\udcfcfung.mp4'} <= set(files_below(workdir))


def test_result_that_can_not_be_read_stays(workdir, fake_moodle, program, recording_url, monkeypatch, caplog):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('meeting.mp4')"))

    def fail(*_):
        raise OSError('The network is down')

    monkeypatch.setattr(external_program, '_find_result', fail)

    _, failed = sync(config, opts)

    assert failed == []
    (folder,) = working_folders(workdir)
    assert (folder / 'meeting.mp4').read_text() == VIDEO
    assert len([record for record in caplog.records if record.levelname == 'WARNING']) == 1


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no such modes')
def test_recording_in_a_folder_without_rights_is_found(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('a/b/1.mp4'); os.chmod('a/b', 0)"))

    sync(config, opts)

    (stored,) = changed_files(StateRecorder(config, opts).get_stored_files())
    assert os.path.basename(stored.saved_to) == '1.mp4'


def test_foreign_file_in_a_moved_folder_stays_after_a_failing_database(
    workdir, fake_moodle, program, recording_url, monkeypatch
):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('Slides/a/1.mp4'); save('Slides/2.mp4')"))
    folder = workdir / 'Linear Algebra' / 'Week 1'

    def fail_after_another_task_used_the_folder(*_):
        (folder / 'Slides' / 'sheet.pdf').write_bytes(PDF)
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(StateRecorder, 'save_file', fail_after_another_task_used_the_folder)

    _, failed = sync(config, opts)

    assert len(failed) == 1
    assert [path.relative_to(folder).as_posix() for path in sorted(folder.rglob('*'))] == ['Slides', 'Slides/sheet.pdf']


def test_foreign_file_in_a_moved_folder_stays_after_a_cancel(
    workdir, fake_moodle, program, recording_url, blocked_names, caplog
):
    caplog.set_level(logging.DEBUG)
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('Slides/a/1.mp4'); save('parts/1.mp4')"))
    blocked_names.add('parts')
    folder = workdir / 'Linear Algebra' / 'Week 1'

    async def cancel_after_another_task_used_the_folder():
        database = StateRecorder(config, opts)
        changes = await MoodleService(config, opts).fetch_state(database)
        download = asyncio.create_task(DownloadService(changes, config, opts, database).run())
        await asyncio.to_thread(wait_until, lambda: 'can not be moved' in caplog.text)
        (folder / 'Slides' / 'sheet.pdf').write_bytes(PDF)
        download.cancel()

    asyncio.run(cancel_after_another_task_used_the_folder())

    assert [path.relative_to(folder).as_posix() for path in sorted(folder.rglob('*'))] == ['Slides', 'Slides/sheet.pdf']


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has neither such modes nor links without a special right')
def test_protected_folders_and_links_are_deleted_after_a_failing_database(
    workdir, fake_moodle, program, recording_url, monkeypatch
):
    set_modules(fake_moodle, link_module(recording_url))
    code = "save('p/q/1.mp4'); os.symlink('missing', 'broken'); os.chmod('p/q', 0o500)"
    config, opts = configure(workdir, fake_moodle, program(code))

    def fail(*_):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(StateRecorder, 'save_file', fail)

    sync(config, opts)

    assert list((workdir / 'Linear Algebra' / 'Week 1').iterdir()) == []


def test_result_that_can_not_be_stored_leaves_no_copies(workdir, fake_moodle, program, recording_url, monkeypatch):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('chat.txt'); save('parts/1.mp4')"))

    def fail(*_):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(StateRecorder, 'save_file', fail)

    _, failed = sync(config, opts)

    assert len(failed) == 1
    assert list((workdir / 'Linear Algebra' / 'Week 1').iterdir()) == []


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no such modes')
def test_program_that_makes_its_own_folder_read_only(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program("save('meeting.mp4'); os.chmod('.', 0o500)"))

    _, failed = sync(config, opts)

    assert failed == []
    assert 'meeting.mp4' in files_below(workdir)
    assert working_folders(workdir) == []


def test_read_only_file_with_a_second_name_outside_stays_read_only(tmp_path, program):
    outside = tmp_path / 'outside'
    outside.write_text('x')
    outside.chmod(0o444)
    mode = outside.stat().st_mode

    with pytest.raises(ExternalProgramError):
        run_program(program(f"os.link({str(outside)!r}, 'linked'); sys.exit(1)"), tmp_path)

    assert outside.read_text() == 'x'
    assert outside.stat().st_mode == mode


def test_time_of_a_file_with_a_second_name_outside_is_not_changed(
    workdir, fake_moodle, program, recording_url, tmp_path
):
    outside = tmp_path / 'outside.mp4'
    outside.write_text(VIDEO)
    os.utime(outside, (1, 1))
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program(f"os.link({str(outside)!r}, 'video.mp4')"))

    _, failed = sync(config, opts)

    assert failed == []
    assert 'video.mp4' in files_below(workdir)
    assert outside.stat().st_mtime == 1


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows does not delete a folder in use')
def test_program_that_deletes_its_folder_is_done(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    code = "folder = os.getcwd(); os.chdir('..'); os.rmdir(folder)"
    config, opts = configure(workdir, fake_moodle, program(code))

    _, failed = sync(config, opts)

    assert failed == []
    assert working_folders(workdir) == []


def test_skipped_task_stops_its_program(workdir, fake_moodle, program, recording_url, child):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program(child.start_code + 'time.sleep(60)'))
    database = StateRecorder(config, opts)
    service = DownloadService(asyncio.run(MoodleService(config, opts).fetch_state(database)), config, opts, database)
    (task,) = service.all_tasks
    download = threading.Thread(target=asyncio.run, args=(service.run(),))
    download.start()
    wait_until(child.has_started)

    task.request_skip()
    download.join(LIMIT_SECONDS)

    assert not download.is_alive()
    assert task.status.get_error_text() == 'Download skipped by user'
    assert files_below(workdir) == []
    assert working_folders(workdir) == []


def test_cancelled_run_stops_the_program_and_deletes_its_files(workdir, fake_moodle, program, recording_url, child):
    set_modules(fake_moodle, link_module(recording_url))
    ended_by_itself = workdir / 'ended by itself'
    code = child.start_code + f'time.sleep({LIMIT_SECONDS}); save({str(ended_by_itself)!r})'
    config, opts = configure(workdir, fake_moodle, program(code))

    async def cancel_while_the_program_runs():
        database = StateRecorder(config, opts)
        changes = await MoodleService(config, opts).fetch_state(database)
        download = asyncio.create_task(DownloadService(changes, config, opts, database).run())
        await asyncio.to_thread(wait_until, child.has_started)
        # asyncio.run() cancels all other tasks too, as it does after Ctrl+C.
        download.cancel()

    asyncio.run(cancel_while_the_program_runs())

    child.assert_has_ended()
    assert not ended_by_itself.exists()
    assert files_below(workdir) == []
    assert working_folders(workdir) == []
    assert changed_files(StateRecorder(config, opts).get_stored_files()) == []


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows does not start scripts directly')
def test_relative_program_is_not_searched_in_the_download_folder(tmp_path, monkeypatch, output):
    own_folder, course_folder = tmp_path / 'own', tmp_path / 'course'
    for folder in (own_folder, course_folder):
        folder.mkdir()
        (folder / 'tool').write_text(f'#!/bin/sh\necho {folder.name}\n')
        (folder / 'tool').chmod(0o755)
    monkeypatch.chdir(own_folder)

    run_program('./tool %U', course_folder)

    assert output() == ['own']


@pytest.mark.skipif(sys.platform == 'win32', reason='Needs a POSIX shell')
def test_shell_command_of_the_user_docs_is_safe(tmp_path, output):
    url = 'https://a.invalid/?a=$(echo${IFS}pwned)`id`"\''

    async def run():
        with ThreadPoolExecutor(max_workers=1) as thread_pool:
            program = ExternalProgram('sh -c \'printf "%s" "$1" | cat\' sh %U', url, NAMING, LOG)
            async with program.run_in_new_folder(str(tmp_path), thread_pool, lambda: False):
                pass

    asyncio.run(run())

    assert output() == [url]


@pytest.fixture
def as_on_windows(monkeypatch):
    monkeypatch.setattr(external_program, '_ON_WINDOWS', True)


@pytest.mark.skipif(sys.platform != 'win32', reason='A backslash is part of a path only on Windows')
def test_backslashes_of_windows_paths_stay(tmp_path, program):
    code = program('', r'-o D:\Videos\ %U').replace('my program.py', 'tool.py').replace('"', '')
    (tmp_path / 'my program.py').rename(tmp_path / 'tool.py')

    run_program(code, tmp_path)

    assert program.calls == [['-o', 'D:\\Videos\\', 'https://a.invalid/']]


@pytest.mark.parametrize(
    'name', ['tool.bat', 'tool.CMD', 'tool.bat. ', 'cmd', r'C:\Windows\System32\cmd.exe', 'C:/Windows/CMD.EXE']
)
def test_programs_that_cmd_runs_are_refused_on_windows(as_on_windows, monkeypatch, name):
    monkeypatch.setattr(external_program.shutil, 'which', lambda _program: name)

    with pytest.raises(ExternalProgramError, match=r'batch file or cmd\.exe'):
        ExternalProgram('tool %U', 'https://a.invalid/?a&calc', NAMING, LOG)


@pytest.mark.skipif(
    sys.platform != 'win32' or sys.version_info < (3, 12), reason='Only Windows from Python 3.12 on has this rule'
)
def test_bare_name_leads_past_the_start_folder_to_path_on_windows(tmp_path, monkeypatch):
    start_folder, folder_in_path = tmp_path / 'start', tmp_path / 'in path'
    for folder in (start_folder, folder_in_path):
        folder.mkdir()
        (folder / 'tool.exe').touch()
    monkeypatch.chdir(start_folder)
    monkeypatch.setenv('PATH', str(folder_in_path))
    monkeypatch.setenv('NoDefaultCurrentDirectoryInExePath', '1')

    assert os.path.normcase(external_program._find_program('tool')) == os.path.normcase(folder_in_path / 'tool.exe')


@pytest.mark.skipif(sys.platform == 'win32', reason='Links need a special right on Windows')
def test_link_to_cmd_is_refused_on_windows(as_on_windows, monkeypatch, tmp_path):
    (tmp_path / 'tool.exe').symlink_to(tmp_path / 'cmd.exe')
    monkeypatch.setattr(external_program.shutil, 'which', lambda _program: str(tmp_path / 'tool.exe'))

    with pytest.raises(ExternalProgramError, match='cmd.exe'):
        ExternalProgram('tool %U', 'https://a.invalid/', NAMING, LOG)


def test_program_that_can_not_be_started(tmp_path, monkeypatch):
    monkeypatch.setattr(external_program.shutil, 'which', lambda _program: str(tmp_path))

    with pytest.raises(ExternalProgramError, match="'tool' could not be started"):
        run_program('tool %U', tmp_path)


@pytest.mark.parametrize('is_there', [True, False])
def test_sentry_does_not_get_the_folder_of_a_program(tmp_path, sentry, monkeypatch, is_there):
    folder = '-'.join(['folder', 'secret'])
    program = tmp_path / folder / 'tool'
    if is_there:
        monkeypatch.setattr(external_program.shutil, 'which', lambda path: path)
    sentry.connect()

    try:
        run_program(f'"{program}" %U', tmp_path)
    except ExternalProgramError:
        logging.getLogger().exception('The link failed')

    events = json.dumps(sentry.events())
    assert "'tool'" in events
    assert folder not in events
