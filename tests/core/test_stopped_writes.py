"""
A run is stopped while a thread opens, writes or replaces a file. The thread can not be ended, so the task has to wait
for it before the old version gets its name back.
"""

import asyncio
import errno
import io
import os
import shutil
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from pytest_httpserver import HTTPServer
from werkzeug import Response

from moodle_dl.database import StateRecorder
from moodle_dl.downloader import file_work
from moodle_dl.downloader import task as task_module
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.external_program import ExternalProgram
from moodle_dl.downloader.file_work import finish_in_thread
from moodle_dl.downloader.guarded_clients import GuardedYoutubeDL
from moodle_dl.file_naming import FileNaming
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.types import DownloadSkippedError
from moodle_dl.utils import PathTools
from tests.conftest import changed_files, load_configured, sync
from tests.core.test_moved_files import (
    MODIFIED,
    description_with_link,
    files_on_disk,
    resource,
    set_course,
    stored_paths,
    url_activity,
)
from tests.waiting import LIMIT_SECONDS, wait_until_async


class HeldUp:
    "A thread waits here until the test lets it go on."

    def __init__(self):
        self.has_arrived = threading.Event()
        self._may_go_on = threading.Event()

    def wait(self) -> None:
        self.has_arrived.set()
        self._may_go_on.wait(LIMIT_SECONDS)

    def release(self) -> None:
        self._may_go_on.set()


@pytest.fixture
def held_up():
    place = HeldUp()
    yield place
    place.release()


def hold_up_files(monkeypatch, held_up, moment):
    class SlowBytes(io.BufferedWriter):
        def write(self, data):
            held_up.wait()
            return super().write(data)

    class SlowText(io.TextIOWrapper):
        def write(self, text):
            held_up.wait()
            return super().write(text)

    def open_slowly(path, mode, **options):
        if moment == 'opening':
            held_up.wait()
            return open(path, mode, **options)
        if 'b' in mode:
            return SlowBytes(io.FileIO(path, mode.replace('b', '')))
        return SlowText(open(path, mode + 'b'), **options)

    monkeypatch.setattr(file_work, 'open', open_slowly, raising=False)


async def let_others_run():
    for _ in range(200):
        await asyncio.sleep(0)


async def stop_run(config, opts, held_up, look=lambda: None):
    database = StateRecorder(config, opts)
    service = DownloadService(await MoodleService(config, opts).fetch_state(database), config, opts, database)
    run = asyncio.create_task(service.run())
    await wait_until_async(lambda: held_up.has_arrived.is_set() or run.done())
    assert held_up.has_arrived.is_set(), (run, [(t.file, t.status) for t in service.all_tasks])
    run.cancel()
    await let_others_run()
    # As asyncio.run() does it at its end, for example after a second Ctrl+C.
    for task in asyncio.all_tasks() - {asyncio.current_task()}:
        task.cancel()
    await let_others_run()
    look()
    held_up.release()
    await asyncio.wait([run])
    for task in service.all_tasks:
        await asyncio.to_thread(task.thread_pool.shutdown)


CONTENT = {'old': b'old version', 'new': b'the new version'}


def page(version):
    module = description_with_link(501, 'label', f'https://example.invalid/{version}')
    return {**module, 'description': f'<p>{CONTENT[version].decode()}</p>{module["description"]}'}


def known_versions(config, opts):
    "The path and the content that the next run finds for each entry if the process ends now"
    known = {}
    for file in changed_files(StateRecorder(config, opts).get_stored_files()):
        with open(file.saved_to, 'rb') as saved_file:
            known[os.path.basename(file.saved_to)] = saved_file.read()
    return known


def modules_of(way, site, version):
    timemodified = MODIFIED + (50 if version == 'new' else 0)
    if way == 'file':
        return resource(site, 501, CONTENT[version], timemodified=timemodified)
    if way == 'page':
        return page(version)
    if way == 'shortcut':
        return url_activity(501, 'Link', f'https://example.invalid/{version}', timemodified)
    return url_activity(501, 'Note', f'data:text/plain,{version}', timemodified)


WAYS = ['file', 'page', 'shortcut', 'data address']


@pytest.fixture
def changed(workdir, fake_moodle):
    "@return: A function that saves the old version of the modules, and then Moodle has the new one"

    def save_old_version(*ways):
        config, opts = load_configured(workdir, fake_moodle, download_descriptions=True, write_url_link=True)
        for version in ('old', 'new'):
            modules = [
                {**modules_of(way, fake_moodle, version), 'id': 501 + number, 'name': f'Item {number}'}
                for number, way in enumerate(ways)
            ]
            set_course(fake_moodle, Week_1=modules)
            if version == 'old':
                sync(config, opts)
        return config, opts

    return save_old_version


def with_old_versions(files):
    return {f'{os.path.splitext(path)[0]}_old{os.path.splitext(path)[1]}': files[path] for path in files}


def check_next_run(config, opts, workdir, old_files):
    _, failed = sync(config, opts)

    assert failed == []
    files = files_on_disk(workdir)
    old_versions = with_old_versions(old_files)
    assert files.keys() == old_files.keys() | old_versions.keys()
    assert old_versions.items() <= files.items()
    assert all(b'new' in files[path] for path in old_files)


@pytest.mark.parametrize('moment', ['opening', 'writing'])
@pytest.mark.parametrize('way', WAYS)
def test_a_stop_while_a_new_version_is_written_keeps_the_old_one(workdir, changed, monkeypatch, held_up, way, moment):
    config, opts = changed(way)
    old_files, old_paths = files_on_disk(workdir), stored_paths(config, opts)
    assert len(old_files) == 1
    known = []

    with monkeypatch.context() as patch:
        hold_up_files(patch, held_up, moment)
        asyncio.run(stop_run(config, opts, held_up, lambda: known.append(known_versions(config, opts))))

    assert known == [{os.path.basename(path): content for path, content in with_old_versions(old_files).items()}]
    assert files_on_disk(workdir) == old_files
    assert stored_paths(config, opts) == old_paths
    check_next_run(config, opts, workdir, old_files)


@pytest.mark.parametrize('moment', ['opening', 'writing'])
@pytest.mark.parametrize('way', WAYS)
def test_the_run_after_a_killed_one_knows_the_old_version_and_the_new_one(
    workdir, changed, monkeypatch, held_up, tmp_path_factory, way, moment
):
    config, opts = changed(way)
    [old_content] = files_on_disk(workdir).values()
    at_the_end = tmp_path_factory.mktemp('killed') / 'copy'

    with monkeypatch.context() as patch:
        hold_up_files(patch, held_up, moment)
        asyncio.run(stop_run(config, opts, held_up, lambda: shutil.copytree(workdir, at_the_end)))
    shutil.rmtree(workdir)
    shutil.copytree(at_the_end, workdir)
    _, failed = sync(config, opts)

    assert failed == []
    [new_content] = known_versions(config, opts).values()
    assert b'new' in new_content
    [old_file] = changed_files(StateRecorder(config, opts).get_old_files())
    with open(old_file.saved_to, 'rb') as old_version:
        assert old_version.read() == old_content


@pytest.fixture
def check_at_each_step(monkeypatch):
    "@return: A function that gets another one, which is called before and after each change of a name or an entry"

    def observe(check):
        def observed(function):
            def call(*args, **options):
                check()
                result = function(*args, **options)
                check()
                return result

            return call

        for place, name in [
            (os, 'link'),
            (os, 'remove'),
            (os, 'unlink'),
            (os, 'replace'),
            (shutil, 'move'),
            (StateRecorder, 'store_new_path'),
            (StateRecorder, 'save_file'),
            (file_work, 'open'),
        ]:
            monkeypatch.setattr(place, name, observed(getattr(place, name, open)), raising=False)

    return observe


@pytest.mark.parametrize('arrives', [True, False])
@pytest.mark.parametrize('way', WAYS)
def test_at_each_step_the_database_names_a_complete_version(
    workdir, changed, check_at_each_step, monkeypatch, way, arrives
):
    config, opts = changed(way)
    [old_content] = files_on_disk(workdir).values()
    known = []
    check_at_each_step(lambda: known.extend(known_versions(config, opts).values()))
    if not arrives:

        def fail(*_):
            raise OSError(errno.EIO, 'Input/output error')

        monkeypatch.setattr(PathTools, 'flush_to_disk', fail)

    _, failed = sync(config, opts)

    assert len(failed) == (0 if arrives else 1)
    [last_content] = known_versions(config, opts).values()
    assert (b'new' in last_content) == arrives
    assert len(known) > 6
    assert set(known) <= {old_content, last_content}


@pytest.mark.parametrize('way', WAYS)
def test_a_drive_without_second_names_keeps_both_versions(workdir, changed, monkeypatch, way):
    config, opts = changed(way)
    old_files = files_on_disk(workdir)

    def fail(*_):
        raise OSError(errno.ENOTSUP, 'Operation not supported')

    monkeypatch.setattr(os, 'link', fail)

    check_next_run(config, opts, workdir, old_files)
    [old_file] = changed_files(StateRecorder(config, opts).get_old_files())
    assert os.path.basename(old_file.saved_to) in {os.path.basename(path) for path in with_old_versions(old_files)}


@pytest.mark.skipif(sys.platform == 'win32', reason='Links need a special right on Windows')
def test_a_link_of_the_student_stays_a_link(workdir, changed):
    config, opts = changed('file')
    [path] = files_on_disk(workdir)
    path = workdir / 'Linear Algebra' / path
    target = workdir / 'on another drive.pdf'
    path.rename(target)
    path.symlink_to(target)

    sync(config, opts)

    assert path.with_stem(f'{path.stem}_old').readlink() == target
    assert target.read_bytes() == CONTENT['old']
    assert path.read_bytes() == CONTENT['new']


@pytest.mark.parametrize('has_second_names', [True, False])
@pytest.mark.parametrize('locked_from', ['the rename', 'the way back'])
def test_a_locked_database_still_names_the_old_version(workdir, changed, monkeypatch, locked_from, has_second_names):
    config, opts = changed('file')
    store_new_path = StateRecorder.store_new_path
    stored = []

    def store_until_locked(database, file):
        if locked_from == 'the rename' or stored:
            raise sqlite3.OperationalError('database is locked')
        stored.append(file.saved_to)
        store_new_path(database, file)

    def fail(*_):
        raise OSError(errno.EIO, 'Input/output error')

    with monkeypatch.context() as patch:
        patch.setattr(StateRecorder, 'store_new_path', store_until_locked)
        patch.setattr(PathTools, 'flush_to_disk', fail)
        if not has_second_names:
            patch.setattr(os, 'link', fail)
        _, failed = sync(config, opts)

    assert len(failed) == 1
    name = 'slides.pdf' if locked_from == 'the rename' else 'slides_old.pdf'
    assert known_versions(config, opts) == {name: CONTENT['old']}
    assert list(files_on_disk(workdir).values()) == [CONTENT['old']]


@pytest.mark.parametrize('way', WAYS)
def test_a_new_version_is_safe_from_a_power_failure_before_the_database_names_it(changed, monkeypatch, way):
    config, opts = changed(way)
    flush_to_disk, save_file = PathTools.flush_to_disk, StateRecorder.save_file
    safe, saved = [], []

    def note_flush(file):
        flush_to_disk(file)
        safe.append(file.name)

    def note_save(database, file, *args):
        assert file.saved_to in safe
        saved.append(file.saved_to)
        save_file(database, file, *args)

    monkeypatch.setattr(PathTools, 'flush_to_disk', note_flush)
    monkeypatch.setattr(StateRecorder, 'save_file', note_save)

    _, failed = sync(config, opts)

    assert failed == []
    assert len(saved) == 1


def test_a_stop_of_many_downloads_keeps_all_old_versions(workdir, changed, monkeypatch, held_up):
    config, opts = changed(*WAYS * 4)
    old_files, old_paths = files_on_disk(workdir), stored_paths(config, opts)
    assert len(old_files) == 16

    with monkeypatch.context() as patch:
        hold_up_files(patch, held_up, 'opening')
        asyncio.run(stop_run(config, opts, held_up))

    assert files_on_disk(workdir) == old_files
    assert stored_paths(config, opts) == old_paths


@pytest.mark.parametrize('way', WAYS)
def test_skip_during_a_write_leaves_a_complete_version(workdir, changed, monkeypatch, held_up, way):
    config, opts = changed(way)
    old_files = files_on_disk(workdir)
    [(path, old_content)] = old_files.items()

    async def skip_during_write():
        database = StateRecorder(config, opts)
        service = DownloadService(await MoodleService(config, opts).fetch_state(database), config, opts, database)
        run = asyncio.create_task(service.run())
        await wait_until_async(held_up.has_arrived.is_set)
        service.request_stop()
        await let_others_run()
        held_up.release()
        await run

    with monkeypatch.context() as patch:
        hold_up_files(patch, held_up, 'writing')
        asyncio.run(skip_during_write())

    files = files_on_disk(workdir)
    if files != old_files:
        assert files.keys() == {path, *with_old_versions(old_files)}
        assert b'new' in files[path]
        assert old_content in files.values()
    assert known_versions(config, opts) == {os.path.basename(path): files[path]}


@pytest.mark.parametrize('way', WAYS)
def test_a_full_disk_when_a_file_is_closed_keeps_the_old_version(workdir, changed, monkeypatch, way):
    config, opts = changed(way)
    old_files, old_paths = files_on_disk(workdir), stored_paths(config, opts)

    class FullDisk:
        def __init__(self, file):
            self._file = file

        def __getattr__(self, name):
            return getattr(self._file, name)

        def close(self):
            if not self._file.closed:
                self._file.close()
                raise OSError(errno.ENOSPC, 'No space left on device')

    monkeypatch.setattr(file_work, 'open', lambda *args, **options: FullDisk(open(*args, **options)), raising=False)
    monkeypatch.setattr(task_module.Task, 'MAX_DL_RETRIES', 1)

    _, failed = sync(config, opts)

    assert ['No space left' in str(task.status.error) for task in failed] == [True]
    assert files_on_disk(workdir) == old_files
    assert stored_paths(config, opts) == old_paths


def test_the_user_hears_once_that_a_stopped_run_still_waits(changed, monkeypatch, held_up, caplog):
    config, opts = changed('file', 'page')
    caplog.set_level('INFO')
    monkeypatch.setattr(DownloadService, 'SECONDS_BEFORE_NOTE_OF_WAITING', 0)
    hold_up_files(monkeypatch, held_up, 'opening')
    notes = []

    def look():
        notes.extend(message for message in caplog.messages if message.startswith('Stopped.'))

    asyncio.run(stop_run(config, opts, held_up, look))

    assert len(notes) == 1
    assert sum(message.startswith('Stopped.') for message in caplog.messages) == 1


def test_a_run_that_ends_by_itself_says_nothing_about_waiting(changed, monkeypatch, caplog):
    config, opts = changed('file')
    caplog.set_level('INFO')
    monkeypatch.setattr(DownloadService, 'SECONDS_BEFORE_NOTE_OF_WAITING', 0)

    sync(config, opts)

    assert 'Stopped.' not in caplog.text


@pytest.mark.parametrize('moment', ['opening', 'writing'])
@pytest.mark.parametrize('way', WAYS)
def test_a_stop_while_a_first_version_is_written_leaves_no_file(
    workdir, fake_moodle, monkeypatch, held_up, way, moment
):
    config, opts = load_configured(workdir, fake_moodle, download_descriptions=True, write_url_link=True)
    set_course(fake_moodle, Week_1=[modules_of(way, fake_moodle, 'new')])
    hold_up_files(monkeypatch, held_up, moment)

    asyncio.run(stop_run(config, opts, held_up))

    assert files_on_disk(workdir) == {}
    assert changed_files(StateRecorder(config, opts).get_stored_files()) == []


def test_a_second_stop_does_not_interrupt_the_move_to_another_drive(workdir, fake_moodle, monkeypatch, held_up):
    config, opts = load_configured(workdir, fake_moodle)
    module = resource(fake_moodle, 501)
    set_course(fake_moodle, Week_1=[module])
    sync(config, opts)
    set_course(fake_moodle, Introduction=[module])
    copy_to_disk = task_module._copy_to_disk

    def is_another_drive(*_):
        raise OSError(errno.EXDEV, 'Invalid cross-device link')

    def copy_late(*args):
        held_up.wait()
        copy_to_disk(*args)

    monkeypatch.setattr(os, 'replace', is_another_drive)
    monkeypatch.setattr(task_module, '_copy_to_disk', copy_late)

    asyncio.run(stop_run(config, opts, held_up))

    assert files_on_disk(workdir) == {'Week 1/slides.pdf': b'slides'}
    assert stored_paths(config, opts) == ['Week 1/slides.pdf']


def test_a_stopped_copy_is_not_written_to_the_disk(tmp_path, monkeypatch):
    source = tmp_path / 'video.mp4'
    source.write_bytes(b'video')
    should_stop = threading.Event()
    flushed = []
    monkeypatch.setattr(PathTools, 'flush_to_disk', flushed.append)

    should_stop.set()
    task_module._copy_to_disk(str(source), str(tmp_path / 'copy.mp4'), should_stop)

    assert flushed == []


@pytest.fixture
def lecture(workdir, fake_moodle, monkeypatch):
    "yt-dlp takes the name from the last part of the address, so both versions of the video get the same one."
    # Then the page counts as one of a known video site, and nothing else is tried after yt-dlp.
    monkeypatch.setattr(task_module.Task.YtLogger, 'warning', lambda *_: None)
    with HTTPServer(host='127.0.0.1', threaded=True) as site:
        for page_address in ('/a/lecture', '/b/lecture'):
            site.expect_request(page_address).respond_with_data(
                '<html><title>Lecture</title><video src="/lecture.mp4"></video></html>', content_type='text/html'
            )
        config, opts = load_configured(workdir, fake_moodle, download_linked_files=True)
        set_course(fake_moodle, Week_1=[url_activity(501, 'Recording', site.url_for('/a/lecture'))])
        site.expect_oneshot_request('/lecture.mp4').respond_with_data(b'old' * 1000, content_type='video/mp4')
        sync(config, opts)
        set_course(fake_moodle, Week_1=[url_activity(501, 'Recording', site.url_for('/b/lecture'), MODIFIED + 50)])
        yield site, config, opts


def videos(workdir):
    return {path.name: path.read_bytes() for path in workdir.rglob('*.mp4')}


def path_of_old_video(workdir):
    [path] = workdir.rglob('*.mp4')
    return path


def stored_video(config, opts):
    [file] = changed_files(StateRecorder(config, opts).get_stored_files())
    return file.saved_to


def test_a_stop_ends_yt_dlp_before_the_old_video_is_back(workdir, lecture, held_up):
    site, config, opts = lecture
    before, path = videos(workdir), path_of_old_video(workdir)

    def send_slowly(_request):
        def pieces():
            yield b'new' * 500
            held_up.wait()
            # More than one block of yt-dlp, which looks at the wish after each
            for _ in range(20):
                yield b'new' * 5000

        headers = {'Content-Length': str(3 * 500 + 20 * 3 * 5000)}
        return Response(pieces(), content_type='video/mp4', headers=headers)

    site.expect_request('/lecture.mp4').respond_with_handler(send_slowly)

    asyncio.run(stop_run(config, opts, held_up))

    assert videos(workdir) == before
    assert stored_video(config, opts) == str(path)


@pytest.mark.parametrize('is_finished', [True, False], ids=['finished', 'not finished'])
def test_the_old_video_is_always_known_while_ffmpeg_can_not_be_stopped(
    workdir, lecture, monkeypatch, held_up, is_finished
):
    _site, config, opts = lecture
    path = path_of_old_video(workdir)
    old_video = path.read_bytes()
    seen = []

    def work_without_looking_at_the_wish(_ydl, _url):
        held_up.wait()
        if is_finished:
            path.write_bytes(b'new')
        return 0

    def look():
        # What the next run finds if the window ends the process now
        with open(stored_video(config, opts), 'rb') as video:
            seen.append(video.read())

    monkeypatch.setattr(GuardedYoutubeDL, 'download', work_without_looking_at_the_wish)

    asyncio.run(stop_run(config, opts, held_up, look))

    assert seen == [old_video]
    old_path = path.with_stem(f'{path.stem}_old') if is_finished else path
    assert stored_video(config, opts) == str(old_path)
    assert videos(workdir) == ({path.name: b'new'} if is_finished else {}) | {old_path.name: old_video}


def test_a_new_video_is_safe_from_a_power_failure_before_the_database_names_it(workdir, lecture, monkeypatch):
    site, config, opts = lecture
    path, old_video = path_of_old_video(workdir), path_of_old_video(workdir).read_bytes()
    site.expect_request('/lecture.mp4').respond_with_data(b'new' * 1000, content_type='video/mp4')
    safe = []
    monkeypatch.setattr(PathTools, 'flush_to_disk', lambda file: safe.append(file.name))

    _, failed = sync(config, opts)

    assert failed == []
    assert stored_video(config, opts) in safe
    assert videos(workdir) == {path.name: b'new' * 1000, f'{path.stem}_old.mp4': old_video}


def test_the_old_video_is_known_while_an_external_program_works(workdir, lecture, monkeypatch, held_up):
    _site, config, opts = lecture
    config.set_property('external_file_downloaders', {'127.0.0.1': f'"{sys.executable}" %U'.replace('\\', '/')})
    before, path = videos(workdir), path_of_old_video(workdir)
    known = []

    def work_without_looking_at_the_wish(*_):
        held_up.wait()
        raise DownloadSkippedError()

    monkeypatch.setattr(ExternalProgram, '_run_until_end', work_without_looking_at_the_wish)

    asyncio.run(stop_run(config, opts, held_up, lambda: known.append(known_versions(config, opts))))

    assert known == [{f'{path.stem}_old.mp4': before[path.name]}]
    assert videos(workdir) == before
    assert stored_video(config, opts) == str(path)


def test_a_second_stop_waits_for_an_external_program(tmp_path):
    started = tmp_path / 'started'
    code = f"open({str(started)!r}, 'w').close(); import time; time.sleep({LIMIT_SECONDS})"
    script = tmp_path / 'program.py'
    script.write_text(code, encoding='utf-8')
    target = tmp_path / 'target'
    target.mkdir()
    command = f'"{sys.executable}" "{script}" %U'.replace('\\', '/')
    program = ExternalProgram(command, 'https://example.invalid/', FileNaming(False), task_module.logging.getLogger())

    async def download(thread_pool):
        async with program.run_in_new_folder(str(target), thread_pool, lambda: False):
            pass

    async def stop_twice(thread_pool):
        work = asyncio.create_task(download(thread_pool))
        await wait_until_async(started.exists)
        work.cancel()
        await asyncio.sleep(0)
        work.cancel()
        await asyncio.wait([work])
        assert work.cancelled()
        assert list(target.iterdir()) == []

    with ThreadPoolExecutor(1) as thread_pool:
        asyncio.run(stop_twice(thread_pool))


def test_work_that_waits_for_a_free_thread_never_starts_after_a_stop(held_up):
    done = []

    async def stop_while_waiting(thread_pool):
        thread_pool.submit(held_up.wait)
        work = asyncio.create_task(finish_in_thread(done.append, 'file', executor=thread_pool))
        await wait_until_async(held_up.has_arrived.is_set)
        await let_others_run()
        work.cancel()
        start = time.monotonic()
        await asyncio.wait([work])
        assert time.monotonic() - start < LIMIT_SECONDS / 2
        assert work.cancelled()

    with ThreadPoolExecutor(1) as thread_pool:
        try:
            asyncio.run(stop_while_waiting(thread_pool))
        finally:
            held_up.release()

    assert done == []


def test_an_error_of_the_thread_arrives_and_after_a_stop_it_is_still_a_stop(held_up):
    def fail():
        held_up.wait()
        raise OSError(errno.ENOSPC, 'No space left on device')

    async def work_and_stop():
        work = asyncio.create_task(finish_in_thread(fail))
        await wait_until_async(held_up.has_arrived.is_set)
        work.cancel()
        await let_others_run()
        held_up.release()
        await asyncio.wait([work])
        assert work.cancelled()
        with pytest.raises(OSError, match='No space'):
            await finish_in_thread(fail)

    asyncio.run(work_and_stop())
