"""
A run is stopped while a thread opens, writes or replaces a file. The thread can not be ended, so the task has to wait
for it before the old version gets its name back.
"""

import asyncio
import errno
import io
import os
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


@pytest.mark.parametrize('moment', ['opening', 'writing'])
@pytest.mark.parametrize('way', WAYS)
def test_a_stop_while_a_new_version_is_written_keeps_the_old_one(
    workdir, fake_moodle, monkeypatch, held_up, way, moment
):
    config, opts = load_configured(workdir, fake_moodle, download_descriptions=True, write_url_link=True)
    set_course(fake_moodle, Week_1=[modules_of(way, fake_moodle, 'old')])
    sync(config, opts)
    old_files, old_paths = files_on_disk(workdir), stored_paths(config, opts)
    set_course(fake_moodle, Week_1=[modules_of(way, fake_moodle, 'new')])

    with monkeypatch.context() as patch:
        hold_up_files(patch, held_up, moment)
        asyncio.run(stop_run(config, opts, held_up))

    assert len(old_files) == 1
    assert files_on_disk(workdir) == old_files
    assert stored_paths(config, opts) == old_paths
    _, failed = sync(config, opts)
    assert failed == []
    files = files_on_disk(workdir)
    [(path, old_content)] = old_files.items()
    stem, extension = os.path.splitext(path)
    assert files.keys() == {path, f'{stem}_old{extension}'}
    assert files[f'{stem}_old{extension}'] == old_content
    assert b'new' in files[path]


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


@pytest.fixture
def lecture(workdir, fake_moodle, monkeypatch):
    "The same video at another address, so yt-dlp saves the new version under the name of the old one."
    # Then the page counts as one of a known video site, and nothing else is tried after yt-dlp.
    monkeypatch.setattr(task_module.Task.YtLogger, 'warning', lambda *_: None)
    with HTTPServer(host='127.0.0.1', threaded=True) as site:
        site.expect_request('/lecture').respond_with_data(
            '<html><title>Lecture</title><video src="/lecture.mp4"></video></html>', content_type='text/html'
        )
        config, opts = load_configured(workdir, fake_moodle, download_linked_files=True)
        address = site.url_for('/lecture')
        set_course(fake_moodle, Week_1=[url_activity(501, 'Recording', address)])
        site.expect_oneshot_request('/lecture.mp4').respond_with_data(b'old' * 1000, content_type='video/mp4')
        sync(config, opts)
        set_course(fake_moodle, Week_1=[url_activity(501, 'Recording', f'{address}?version=2', MODIFIED + 50)])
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
