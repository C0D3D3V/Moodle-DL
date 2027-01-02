"""A failed task deletes only files it created itself."""

import asyncio
import errno
import os
import sqlite3
import sys
import threading

import pytest
from pytest_httpserver import HTTPServer
from werkzeug import Response

from moodle_dl.database import StateRecorder
from moodle_dl.downloader import file_work
from moodle_dl.downloader import task as task_module
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.task import Task
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.utils import PathTools
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import FakeMoodle, resource_module, section
from tests.waiting import LIMIT_SECONDS, wait_until_async

PDF = b'%PDF-1.4 notes\n'


def add_module(site, module, section_name='Week 1'):
    site.ws['core_enrol_get_users_courses'] = []
    site.add_course(101, 'Linear Algebra', [section(11, section_name, [module])])


def test_failed_link_does_not_delete_a_file_that_took_its_name(workdir, fake_moodle, monkeypatch):
    link = resource_module(501, 'Skript.pdf', 'https://example.invalid/x', 'Skript.pdf', 0, 1)
    link['modname'] = 'index_mod-test'
    add_module(fake_moodle, link)
    config, opts = load_configured(workdir, fake_moodle)
    script = workdir / 'Linear Algebra' / 'Week 1' / 'Skript.pdf'

    async def fail_after_another_task_used_the_name(*_):
        script.write_bytes(PDF)
        raise ConnectionError('gone')

    monkeypatch.setattr(Task, 'get_head_infos', fail_after_another_task_used_the_name)

    _, failed = sync(config, opts)

    assert len(failed) == 1
    assert script.read_bytes() == PDF


@pytest.mark.skipif(sys.platform == 'win32', reason='Links need a special right on Windows')
def test_download_does_not_write_through_a_link_to_a_missing_drive(workdir, fake_moodle):
    url = fake_moodle.add_file('42/mod_resource/content/1/notes.pdf', PDF)
    add_module(fake_moodle, resource_module(501, 'Notes', url, 'notes.pdf', len(PDF), 1))
    folder = workdir / 'Linear Algebra' / 'Week 1'
    folder.mkdir(parents=True)
    target = workdir / 'notes on another drive.pdf'
    (folder / 'notes.pdf').symlink_to(target)

    sync(*load_configured(workdir, fake_moodle))

    assert not target.exists()
    assert (folder / 'notes_01.pdf').read_bytes() == PDF


def test_failed_download_leaves_no_incomplete_file(workdir, fake_moodle):
    url = f'{fake_moodle.base_url}webservice/pluginfile.php/1/gone.pdf'
    add_module(fake_moodle, resource_module(501, 'Notes', url, 'gone.pdf', 9, 1))
    config, opts = load_configured(workdir, fake_moodle)

    _, failed = sync(config, opts)

    assert len(failed) == 1
    assert [path for path in (workdir / 'Linear Algebra').rglob('*') if path.is_file()] == []
    assert changed_files(StateRecorder(config, opts).get_stored_files()) == []


def test_moved_file_is_back_at_its_old_path_after_an_error(workdir, fake_moodle, monkeypatch):
    url = fake_moodle.add_file('42/mod_resource/content/1/notes.pdf', PDF)
    module = resource_module(501, 'Notes', url, 'notes.pdf', len(PDF), 1)
    add_module(fake_moodle, module)
    config, opts = load_configured(workdir, fake_moodle)
    sync(config, opts)
    add_module(fake_moodle, module, section_name='Introduction')

    def fail(*_):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(StateRecorder, 'move_file', fail)

    _, failed = sync(config, opts)

    assert len(failed) == 1
    (notes,) = workdir.rglob('notes*.pdf')
    assert notes.parent.name == 'Week 1'
    assert notes.read_bytes() == PDF


def test_unfinished_file_that_can_not_be_removed_is_still_reported(workdir, fake_moodle, monkeypatch):
    url = f'{fake_moodle.base_url}webservice/pluginfile.php/1/gone.pdf'
    add_module(fake_moodle, resource_module(501, 'Notes', url, 'gone.pdf', 9, 1))
    config, opts = load_configured(workdir, fake_moodle)

    def fail(_path):
        raise PermissionError('the file is in use')

    monkeypatch.setattr(PathTools, 'remove_file', fail)

    _, failed = sync(config, opts)

    assert [task.file.module_name for task in failed] == ['Notes']


@pytest.fixture
def opened_files(monkeypatch):
    "Every file the downloads open."
    opened = []

    def remember(*args, **options):
        opened.append(open(*args, **options))
        return opened[-1]

    monkeypatch.setattr(file_work, 'open', remember, raising=False)
    return opened


@pytest.fixture
def server_may_go_on():
    event = threading.Event()
    yield event
    event.set()


async def cancel_download(config, opts, when):
    database = StateRecorder(config, opts)
    service = DownloadService(await MoodleService(config, opts).fetch_state(database), config, opts, database)
    download = asyncio.create_task(service.run())
    await wait_until_async(lambda: when(service))
    # asyncio.run() cancels all other tasks too, as it does after Ctrl+C.
    download.cancel()


@pytest.mark.parametrize('connection_breaks', [False, True], ids=['stalled', 'waits for the next try'])
def test_cancelled_download_closes_and_deletes_its_file(
    workdir, fake_moodle, monkeypatch, opened_files, server_may_go_on, connection_breaks
):
    def answer(_site, request):
        def chunks():
            yield PDF
            if not connection_breaks:
                server_may_go_on.wait(LIMIT_SECONDS)

        if 'Range' in request.headers:
            return Response(PDF[:5], status=206, headers={'Content-Range': 'bytes 0-4/1000'})
        return Response(chunks(), headers={'Content-Length': '1000'})

    monkeypatch.setattr(FakeMoodle, '_handle_file', answer)
    url = fake_moodle.add_file('42/mod_resource/content/1/notes.pdf', PDF)
    add_module(fake_moodle, resource_module(501, 'Notes', url, 'notes.pdf', 1000, 1))
    config, opts = load_configured(workdir, fake_moodle)
    was_closed = []
    remove_file = PathTools.remove_file

    def remove_and_look(path):
        was_closed.extend(file.closed for file in opened_files)
        remove_file(path)

    monkeypatch.setattr(PathTools, 'remove_file', remove_and_look)
    waits_for_the_next_try = threading.Event()
    sleep = asyncio.sleep

    async def sleep_and_tell(seconds):
        if seconds == 1:
            waits_for_the_next_try.set()
        await sleep(seconds)

    monkeypatch.setattr('moodle_dl.downloader.task.asyncio.sleep', sleep_and_tell)

    def is_time_to_cancel(service):
        return waits_for_the_next_try.is_set() if connection_breaks else service.status.bytes_downloaded > 0

    asyncio.run(cancel_download(config, opts, is_time_to_cancel))

    assert was_closed == [True]
    assert [path for path in (workdir / 'Linear Algebra').rglob('*') if path.is_file()] == []
    assert changed_files(StateRecorder(config, opts).get_stored_files()) == []


def test_cancelled_move_to_another_drive_keeps_the_old_file(workdir, fake_moodle, monkeypatch):
    content = PDF * 200_000
    url = fake_moodle.add_file('42/mod_resource/content/1/notes.pdf', content)
    module = resource_module(501, 'Notes', url, 'notes.pdf', len(content), 1)
    add_module(fake_moodle, module)
    config, opts = load_configured(workdir, fake_moodle)
    sync(config, opts)
    add_module(fake_moodle, module, section_name='Introduction')
    has_started = threading.Event()
    was_told_to_stop = []
    copy_to_disk = task_module._copy_to_disk

    def is_another_drive(*_):
        raise OSError(errno.EXDEV, 'Invalid cross-device link')

    def copy_until_cancelled(source, target, should_stop):
        has_started.set()
        was_told_to_stop.append(should_stop.wait(LIMIT_SECONDS))
        copy_to_disk(source, target, should_stop)

    monkeypatch.setattr(os, 'replace', is_another_drive)
    monkeypatch.setattr(task_module, '_copy_to_disk', copy_until_cancelled)

    asyncio.run(cancel_download(config, opts, lambda _service: has_started.is_set()))

    assert was_told_to_stop == [True]
    (notes,) = workdir.rglob('notes*.pdf')
    assert notes.parent.name == 'Week 1'
    assert notes.read_bytes() == content
    (stored,) = changed_files(StateRecorder(config, opts).get_stored_files())
    assert stored.saved_to == str(notes)


def test_skipped_video_stops_yt_dlp(workdir, fake_moodle, monkeypatch):
    with HTTPServer(host='127.0.0.1') as video_site:
        video_site.expect_request('/lecture').respond_with_data(
            '<html><title>Lecture</title><video src="/lecture.mp4"></video></html>', content_type='text/html'
        )
        # More would block the server, because nobody reads the rest.
        video_site.expect_request('/lecture.mp4').respond_with_data(b'v' * 50_000, content_type='video/mp4')
        link = resource_module(501, 'Recording', video_site.url_for('/lecture'), 'Recording', 0, 1)
        link['modname'] = 'url'
        link['contents'][0]['type'] = 'url'
        add_module(fake_moodle, link)
        config, opts = load_configured(workdir, fake_moodle, download_linked_files=True)
        yt_hook = Task.yt_hook

        def skip_while_downloading(task, data):
            task.status.skip_requested = True
            yt_hook(task, data)

        monkeypatch.setattr(Task, 'yt_hook', skip_while_downloading)

        _, failed = sync(config, opts)

    assert [task.status.get_error_text() for task in failed] == ['Download skipped by user']
    assert list(workdir.rglob('*.mp4')) == []
