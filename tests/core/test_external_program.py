"""Programs of external_file_downloaders: what they get, where their files end up, and that they always end."""

import asyncio
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from pytest_httpserver import HTTPServer

from moodle_dl.database import StateRecorder
from moodle_dl.downloader import external_program
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.external_program import ExternalProgram, ExternalProgramError
from moodle_dl.moodle.moodle_service import MoodleService
from tests.conftest import changed_files, load_configured, run_cli, sync, write_config
from tests.fake_moodle import TOKEN, resource_module, section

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
        ExternalProgram(f'"{sys.executable}" %U', url)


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


@pytest.mark.parametrize('value', [['bbb-dl %U'], {'127.0.0.1': ['bbb-dl', '%U']}, 'bbb-dl %U', None])
def test_option_of_the_wrong_type_is_ignored(workdir, fake_moodle, caplog, value):
    config, _ = load_configured(workdir, fake_moodle, external_file_downloaders=value)

    assert config.get_external_file_downloaders() == {}
    assert 'external_file_downloaders in config.json must' in caplog.text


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


def run_program(command, folder, should_stop=lambda: False):
    lines = []
    external = ExternalProgram(command, 'https://a.invalid/')
    with ThreadPoolExecutor(max_workers=1) as thread_pool:
        return asyncio.run(external.run(str(folder), thread_pool, should_stop, lines.append)), lines


def test_long_output_does_not_block(tmp_path, program):
    code = """
for number in range(20_000):
    print('error', number, file=sys.stderr)
sys.stdout.write('x' * 1_000_000)
for percent in range(3):
    sys.stdout.write(f'\\r{percent} %')
"""

    is_done, lines = run_program(program(code), tmp_path)

    assert is_done
    assert 'error 19999' in lines
    assert lines[-2:] == ['1 %', '2 %']
    assert max(len(line) for line in lines) <= 1000


START_CHILD = """
import subprocess
code = "import time\\nwhile True:\\n    open('alive', 'a').write('.'); time.sleep(0.02)"
subprocess.Popen([sys.executable, '-c', code])
while not os.path.exists('alive'):
    time.sleep(0.01)
print('child runs', flush=True)
"""


def assert_nothing_writes_to(path):
    size = path.stat().st_size
    time.sleep(0.5)
    assert path.stat().st_size == size


@pytest.mark.skipif(
    sys.platform == 'win32', reason='Windows does not tell which processes an ended program has started'
)
def test_process_that_the_program_leaves_behind_is_ended(tmp_path, program):
    is_done, _ = run_program(program(START_CHILD), tmp_path)

    assert is_done
    assert_nothing_writes_to(tmp_path / 'alive')


def test_stopped_program_ends_with_its_children(tmp_path, program):
    alive = tmp_path / 'alive'

    is_done, _ = run_program(program(START_CHILD + 'time.sleep(60)'), tmp_path, should_stop=alive.exists)

    assert not is_done
    assert_nothing_writes_to(alive)


@pytest.mark.skipif(sys.platform == 'win32', reason='taskkill gives a program no chance to refuse')
def test_program_that_ignores_the_request_to_end_is_killed(tmp_path, program):
    code = "import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); save('ready'); time.sleep(60)"
    started = time.monotonic()

    is_done, _ = run_program(program(code), tmp_path, should_stop=(tmp_path / 'ready').exists)

    assert not is_done
    assert time.monotonic() - started < 30


def test_skipped_task_stops_its_program(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program(START_CHILD + 'time.sleep(60)'))
    database = StateRecorder(config, opts)
    service = DownloadService(asyncio.run(MoodleService(config, opts).fetch_state(database)), config, opts, database)
    (task,) = service.all_tasks
    download = threading.Thread(target=service.run)
    download.start()
    wait_until(lambda: list(workdir.rglob('alive')))

    task.status.skip_requested = True
    download.join(30)

    assert not download.is_alive()
    assert task.status.get_error_text() == 'Download skipped by user'
    assert files_below(workdir) == []
    assert working_folders(workdir) == []


def test_cancelled_run_stops_the_program_and_deletes_its_files(workdir, fake_moodle, program, recording_url):
    set_modules(fake_moodle, link_module(recording_url))
    config, opts = configure(workdir, fake_moodle, program(START_CHILD + 'time.sleep(60)'))

    async def cancel_while_the_program_runs():
        database = StateRecorder(config, opts)
        changes = await MoodleService(config, opts).fetch_state(database)
        download = asyncio.create_task(DownloadService(changes, config, opts, database).real_run())
        await asyncio.to_thread(wait_until, lambda: list(workdir.rglob('alive')))
        # asyncio.run() cancels all other tasks too, as it does after Ctrl+C.
        download.cancel()

    started = time.monotonic()
    asyncio.run(cancel_while_the_program_runs())

    assert time.monotonic() - started < 50
    assert files_below(workdir) == []
    assert working_folders(workdir) == []
    assert changed_files(StateRecorder(config, opts).get_stored_files()) == []


def wait_until(condition):
    deadline = time.monotonic() + 30
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.02)


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows does not start scripts directly')
def test_relative_program_is_not_searched_in_the_download_folder(tmp_path, monkeypatch, program):
    own_folder, course_folder = tmp_path / 'own', tmp_path / 'course'
    for folder in (own_folder, course_folder):
        folder.mkdir()
        (folder / 'tool').write_text(f'#!/bin/sh\necho {folder.name}\n')
        (folder / 'tool').chmod(0o755)
    monkeypatch.chdir(own_folder)

    _, lines = run_program('./tool %U', course_folder)

    assert lines == ['own']


@pytest.fixture
def as_on_windows(monkeypatch):
    monkeypatch.setattr(external_program, '_ON_WINDOWS', True)


def test_command_with_windows_paths(as_on_windows, monkeypatch):
    monkeypatch.setattr(external_program.shutil, 'which', lambda program: program)
    monkeypatch.setattr(external_program.os.path, 'abspath', lambda path: path)

    external = ExternalProgram(r'"C:\Program Files\bbb-dl.exe" -o D:\Videos\ %U', 'https://a.invalid/')

    assert external._arguments == [r'C:\Program Files\bbb-dl.exe', '-o', 'D:\\Videos\\', 'https://a.invalid/']


@pytest.mark.parametrize('name', ['tool.bat', 'tool.CMD', 'tool.bat. '])
def test_batch_files_are_refused_on_windows(as_on_windows, monkeypatch, name):
    monkeypatch.setattr(external_program.shutil, 'which', lambda _program: name)

    with pytest.raises(ExternalProgramError, match='batch file'):
        ExternalProgram('tool %U', 'https://a.invalid/?a&calc')


def test_program_that_can_not_be_started(tmp_path, monkeypatch):
    monkeypatch.setattr(external_program.shutil, 'which', lambda _program: str(tmp_path))

    with pytest.raises(ExternalProgramError, match="'tool' could not be started"):
        run_program('tool %U', tmp_path)
