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
from pathlib import Path

import pytest
from pytest_httpserver import HTTPServer
from werkzeug import Response

from moodle_dl.core.sync import find_changes
from moodle_dl.database import StateRecorder
from moodle_dl.downloader import file_work
from moodle_dl.downloader import task as task_module
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.external_program import ExternalProgram
from moodle_dl.downloader.fake_download_service import FakeDownloadService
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
from tests.waiting import LIMIT_SECONDS, wait_until, wait_until_async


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
    def write_slowly(write, flush, data):
        start = len(data) // 2 if moment == 'half written' else 0
        write(data[:start])
        flush()
        held_up.wait()
        write(data[start:])
        return len(data)

    class SlowBytes(io.BufferedWriter):
        def write(self, data):
            return write_slowly(super().write, self.flush, data)

    class SlowText(io.TextIOWrapper):
        def write(self, text):
            return write_slowly(super().write, self.flush, text)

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


async def stop_run(config, opts, held_up, look=lambda: None, look_before_the_stop=lambda: None):
    database = StateRecorder(config, opts)
    service = DownloadService(await find_changes(MoodleService(config, opts), database), config, opts, database)
    run = asyncio.create_task(service.run())
    await wait_until_async(lambda: held_up.has_arrived.is_set() or run.done())
    assert held_up.has_arrived.is_set(), (run, [(t.file, t.status) for t in service.all_tasks])
    look_before_the_stop()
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


def name_on_disk(path):
    "Windows drops a dot at the end, which Moodle-DL adds to a name without an extension."
    return os.path.basename(os.path.realpath(path))


def stored_files(config, opts):
    return changed_files(StateRecorder(config, opts).get_stored_files())


def known_versions(config, opts):
    "The name and the content that the next run finds for each entry if the process ends now"
    known = {}
    for file in stored_files(config, opts):
        if os.path.exists(file.saved_to):
            known[name_on_disk(file.saved_to)] = Path(file.saved_to).read_bytes()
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


def fail_to_write(*_):
    raise OSError(errno.EIO, 'Input/output error')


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


@pytest.fixture
def kill_run(workdir, monkeypatch, tmp_path_factory):
    "@return: A function that leaves everything as it is when the process ends while a file is opened or written"

    def kill(config, opts, moment='half written', hold_up=hold_up_files):
        at_the_end = tmp_path_factory.mktemp('killed') / 'copy'
        place = HeldUp()
        with monkeypatch.context() as patch:
            hold_up(patch, place, moment)
            asyncio.run(
                stop_run(config, opts, place, look_before_the_stop=lambda: shutil.copytree(workdir, at_the_end))
            )
        shutil.rmtree(workdir)
        shutil.copytree(at_the_end, workdir)

    return kill


def hold_up_before_the_entry(patch, held_up, _moment):
    "The new version is complete, but the database does not know it yet."
    patch.setattr(task_module, '_flush_to_disk', lambda _path: held_up.wait())


def check_old_versions(config, opts, old_files):
    "The list of outdated copies names them, with their content."
    old_entries = changed_files(StateRecorder(config, opts).get_old_files())
    found = {name_on_disk(entry.saved_to): Path(entry.saved_to).read_bytes() for entry in old_entries}
    assert found == {os.path.basename(path): content for path, content in with_old_versions(old_files).items()}


@pytest.mark.parametrize('times', [1, 2])
@pytest.mark.parametrize('moment', ['opening', 'half written'])
@pytest.mark.parametrize('way', WAYS)
def test_the_run_after_a_killed_one_gives_both_versions_their_names(workdir, changed, kill_run, way, moment, times):
    config, opts = changed(way)
    old_files = files_on_disk(workdir)

    for _ in range(times):
        kill_run(config, opts, moment)

    assert len(files_on_disk(workdir)) == (2 if moment == 'opening' else 1 + times)
    check_next_run(config, opts, workdir, old_files)
    check_old_versions(config, opts, old_files)


@pytest.mark.parametrize('arrives', [True, False])
@pytest.mark.parametrize('way', WAYS)
def test_after_the_end_of_the_process_at_any_step_both_versions_get_their_names(
    workdir, changed, check_at_each_step, monkeypatch, tmp_path_factory, way, arrives
):
    config, opts = changed(way)
    old_files = files_on_disk(workdir)
    folder = tmp_path_factory.mktemp('steps')
    states = {}

    def remember_state():
        state = (tuple(files_on_disk(workdir).items()), tuple(known_versions(config, opts)))
        if state not in states:
            states[state] = folder / str(len(states))
            shutil.copytree(workdir, states[state])

    with monkeypatch.context() as patch:
        check_at_each_step(remember_state, patch)
        if not arrives:
            patch.setattr(PathTools, 'flush_to_disk', fail_to_write)
        sync(config, opts)

    assert len(states) >= 5
    for state, copy in states.items():
        shutil.rmtree(workdir)
        shutil.copytree(copy, workdir)
        _, failed = sync(config, opts)
        assert failed == []
        files = files_on_disk(workdir)
        assert files.keys() == old_files.keys() | with_old_versions(old_files).keys(), state
        assert with_old_versions(old_files).items() <= files.items(), state
        assert all(b'new' in files[path] for path in old_files), state


@pytest.mark.parametrize('content', [b'my own notes', CONTENT['new'] + b' and my notes'])
@pytest.mark.parametrize('way', WAYS)
def test_a_file_of_the_student_at_the_first_path_stays(workdir, changed, kill_run, way, content):
    config, opts = changed(way)
    [(path, old_content)] = files_on_disk(workdir).items()
    kill_run(config, opts)
    own_file = workdir / 'Linear Algebra' / path
    own_file.write_bytes(content)

    _, failed = sync(config, opts)

    assert failed == []
    files = files_on_disk(workdir)
    assert len(files) == 3
    assert files[path] == content
    assert files[next(iter(with_old_versions({path: b''})))] == old_content
    [(new_name, new_content)] = known_versions(config, opts).items()
    assert '_01' in new_name
    assert b'new' in new_content


@pytest.mark.parametrize(
    'new_contents', [(b'red, new', b'green, new'), (b'both the same', b'both the same')], ids=['different', 'equal']
)
def test_files_with_one_name_keep_apart_after_a_killed_run(workdir, fake_moodle, kill_run, new_contents):
    config, opts = load_configured(workdir, fake_moodle)
    set_course(
        fake_moodle, Week_1=[resource(fake_moodle, 501, b'red'), resource(fake_moodle, 502, b'green', timemodified=1)]
    )
    sync(config, opts)
    old_files = files_on_disk(workdir)
    assert len(old_files) == 2
    first, second = new_contents
    modules = [resource(fake_moodle, 501, first, timemodified=MODIFIED + 50), resource(fake_moodle, 502, second)]
    set_course(fake_moodle, Week_1=[*modules, resource(fake_moodle, 503, second)])

    kill_run(config, opts)
    third_file = files_on_disk(workdir).keys() - old_files.keys() - with_old_versions(old_files).keys()
    for path in third_file:
        (workdir / 'Linear Algebra' / path).unlink()
    _, failed = sync(config, opts)

    assert failed == []
    files = files_on_disk(workdir)
    assert len(files) == 5
    assert with_old_versions(old_files).items() <= files.items()
    contents = {file.module_id: Path(file.saved_to).read_bytes() for file in stored_files(config, opts)}
    assert contents == {501: first, 502: second, 503: second}
    assert len({file.saved_to for file in stored_files(config, opts)}) == 3
    paths = {file.module_id: os.path.basename(file.saved_to) for file in stored_files(config, opts)}
    assert {paths[501], paths[502]} == {os.path.basename(path) for path in old_files}


def test_a_shortcut_does_not_show_its_temporary_name(workdir, fake_moodle, kill_run):
    config, opts = load_configured(workdir, fake_moodle, write_link=True)
    set_course(fake_moodle, Week_1=[modules_of('shortcut', fake_moodle, 'old')])
    sync(config, opts)
    old_files = files_on_disk(workdir)
    set_course(fake_moodle, Week_1=[modules_of('shortcut', fake_moodle, 'new')])

    kill_run(config, opts)
    sync(config, opts)

    files = files_on_disk(workdir)
    assert files.keys() == {'Week 1/Link.desktop', 'Week 1/Link_old.desktop'}
    assert files['Week 1/Link.desktop'] == old_files['Week 1/Link.desktop'].replace(b'/old', b'/new')


@pytest.mark.parametrize('between', ['a preview', 'without downloads'])
@pytest.mark.parametrize('way', WAYS)
def test_a_run_without_this_download_leaves_the_repair_to_the_next_one(workdir, changed, kill_run, between, way):
    config, opts = changed(way)
    old_files = files_on_disk(workdir)
    kill_run(config, opts)
    killed = files_on_disk(workdir)

    database = StateRecorder(config, opts)
    changes = asyncio.run(find_changes(MoodleService(config, opts), database))
    if between == 'without downloads':
        asyncio.run(FakeDownloadService(changes, config, opts, database).run())

    assert files_on_disk(workdir) == killed
    check_next_run(config, opts, workdir, old_files)
    check_old_versions(config, opts, old_files)


@pytest.mark.parametrize('way', WAYS)
def test_nothing_is_guessed_if_moodle_does_not_list_the_file_any_more(workdir, fake_moodle, changed, kill_run, way):
    config, opts = changed(way)
    kill_run(config, opts)
    killed = files_on_disk(workdir)
    set_course(fake_moodle, Week_1=[])

    _, failed = sync(config, opts)

    assert failed == []
    assert files_on_disk(workdir) == killed


@pytest.fixture
def check_at_each_step(monkeypatch):
    "@return: A function that gets another one, which is called before and after each change of a name or an entry"

    def observe(check, patch=monkeypatch):
        def observed(function):
            def call(*args, **options):
                check()
                result = function(*args, **options)
                check()
                return result

            return call

        for place, name in [
            (os, 'remove'),
            (os, 'unlink'),
            (os, 'replace'),
            (shutil, 'move'),
            (StateRecorder, 'store_new_path'),
            (StateRecorder, 'save_file'),
            (file_work, 'open'),
        ]:
            patch.setattr(place, name, observed(getattr(place, name, open)), raising=False)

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
        monkeypatch.setattr(PathTools, 'flush_to_disk', fail_to_write)

    _, failed = sync(config, opts)

    assert len(failed) == (0 if arrives else 1)
    [last_content] = known_versions(config, opts).values()
    assert (b'new' in last_content) == arrives
    assert len(known) > 4
    assert set(known) <= {old_content, last_content}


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


@pytest.mark.parametrize('locked_from', ['the rename', 'the way back'])
def test_a_locked_database_still_names_the_old_version(workdir, changed, monkeypatch, locked_from):
    config, opts = changed('file')
    store_new_path = StateRecorder.store_new_path
    stored = []

    def store_until_locked(database, file, first_path=None):
        if locked_from == 'the rename' or stored:
            raise sqlite3.OperationalError('database is locked')
        stored.append(file.saved_to)
        store_new_path(database, file, first_path)

    with monkeypatch.context() as patch:
        patch.setattr(StateRecorder, 'store_new_path', store_until_locked)
        patch.setattr(PathTools, 'flush_to_disk', fail_to_write)
        _, failed = sync(config, opts)

    assert len(failed) == 1
    name = 'slides.pdf' if locked_from == 'the rename' else 'slides_old.pdf'
    assert known_versions(config, opts) == {name: CONTENT['old']}
    assert list(files_on_disk(workdir).values()) == [CONTENT['old']]


def test_an_old_version_gets_its_name_back_after_two_errors_at_once(workdir, changed, monkeypatch):
    config, opts = changed('file')
    old_files = files_on_disk(workdir)
    move, moves = shutil.move, []

    def move_back_only_later(source, target):
        moves.append(target)
        if len(moves) == 2:
            raise PermissionError('opened by another program')
        return move(source, target)

    with monkeypatch.context() as patch:
        store_new_path = StateRecorder.store_new_path

        def is_locked_at_first(*args):
            if len(moves) == 1:
                raise sqlite3.OperationalError('database is locked')
            store_new_path(*args)

        patch.setattr(StateRecorder, 'store_new_path', is_locked_at_first)
        patch.setattr(shutil, 'move', move_back_only_later)
        patch.setattr(PathTools, 'flush_to_disk', fail_to_write)
        sync(config, opts)

    assert len(moves) == 3
    assert files_on_disk(workdir) == old_files
    assert known_versions(config, opts) == {'slides.pdf': CONTENT['old']}


def test_an_old_page_does_not_take_over_what_was_known_about_the_links_of_a_deleted_one(workdir, changed):
    config, opts = changed('page')
    [path] = files_on_disk(workdir)
    old_path = str(workdir / 'Linear Algebra' / next(iter(with_old_versions({path: b''}))))
    database = StateRecorder(config, opts)
    database.store_updated_links([old_path], 7)

    sync(config, opts)

    assert os.path.isfile(old_path)
    assert old_path not in database.get_last_moves_known_to_documents()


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


def send_half(site):
    def hold_up(_patch, held_up, _moment):
        def pieces():
            yield b'new' * 50_000
            held_up.wait()

        site.expect_oneshot_request('/lecture.mp4').respond_with_handler(
            lambda _request: Response(pieces(), content_type='video/mp4', headers={'Content-Length': '300000'})
        )

    return hold_up


@pytest.mark.parametrize('moment', ['in the download', 'before the entry'])
def test_the_run_after_a_killed_one_gives_both_videos_their_names(workdir, lecture, kill_run, moment):
    site, config, opts = lecture
    [(name, old_video)] = videos(workdir).items()
    other_files = [path for path in files_on_disk(workdir) if not path.endswith('.mp4')]
    if moment == 'before the entry':
        site.expect_oneshot_request('/lecture.mp4').respond_with_data(b'new' * 100_000, content_type='video/mp4')
    hold_up = hold_up_before_the_entry if moment == 'before the entry' else send_half(site)

    kill_run(config, opts, hold_up=hold_up)
    site.expect_request('/lecture.mp4').respond_with_data(b'new' * 100_000, content_type='video/mp4')
    _, failed = sync(config, opts)

    assert failed == []
    old_name = f'{name.removesuffix(".mp4")}_old.mp4'
    assert videos(workdir) == {name: b'new' * 100_000, old_name: old_video}
    assert len(files_on_disk(workdir)) == len(other_files) + 2
    assert stored_video(config, opts).endswith(name)


@pytest.fixture
def talk(workdir, fake_moodle, tmp_path_factory):
    "An external program saves talk.mp4 for each link, with the last letter of its address."
    script = tmp_path_factory.mktemp('program') / 'program.py'
    script.write_text("import sys; open('talk.mp4', 'w').write(sys.argv[1][-1])", encoding='utf-8')
    with HTTPServer(host='127.0.0.1', threaded=True) as site:
        for address in ('/old', '/new'):
            site.expect_request(address).respond_with_data('<html></html>', content_type='text/html')
        command = f'"{sys.executable}" "{script}" %U'.replace('\\', '/')
        config, opts = load_configured(
            workdir, fake_moodle, download_linked_files=True, external_file_downloaders={'127.0.0.1': command}
        )
        set_course(fake_moodle, Week_1=[url_activity(501, 'Talk', site.url_for('/old'))])
        sync(config, opts)
        set_course(fake_moodle, Week_1=[url_activity(501, 'Talk', site.url_for('/new'), MODIFIED + 50)])
        yield site, config, opts


@pytest.mark.parametrize('times', [1, 2])
def test_the_run_after_a_killed_one_gives_both_results_of_a_program_their_names(workdir, talk, kill_run, times):
    _site, config, opts = talk
    before = files_on_disk(workdir)

    for _ in range(times):
        kill_run(config, opts, hold_up=hold_up_before_the_entry)
    _, failed = sync(config, opts)

    assert failed == []
    assert videos(workdir) == {'talk.mp4': b'w', 'talk_old.mp4': b'd'}
    assert len(files_on_disk(workdir)) == len(before) + 1


def test_a_finished_file_of_this_run_is_not_taken_for_an_unfinished_one(workdir, fake_moodle, talk, kill_run):
    site, config, opts = talk

    def hold_up_program(patch, held_up, _moment):
        def wait(*_):
            held_up.wait()
            raise DownloadSkippedError()

        patch.setattr(ExternalProgram, '_run_until_end', wait)

    kill_run(config, opts, hold_up=hold_up_program)
    assert videos(workdir).keys() == {'talk_old.mp4'}

    def answer_late(_request):
        wait_until(lambda: 'talk.mp4' in videos(workdir))
        return Response('<html></html>', content_type='text/html')

    site.expect_request('/late/new').respond_with_handler(answer_late)
    modules = [
        url_activity(501, 'Talk', site.url_for('/late/new'), MODIFIED + 50),
        url_activity(502, 'Same talk', site.url_for('/new')),
    ]
    set_course(fake_moodle, Week_1=modules)

    _, failed = sync(config, opts)

    assert failed == []
    assert videos(workdir) == {'talk.mp4': b'w', 'talk_01.mp4': b'w', 'talk_old.mp4': b'd'}
    names = {file.module_id: os.path.basename(file.saved_to) for file in stored_files(config, opts)}
    assert names == {501: 'talk_01.mp4', 502: 'talk.mp4'}


def test_a_finished_file_behind_another_link_is_not_taken_for_an_unfinished_one(workdir, fake_moodle, kill_run):
    def pdf_files():
        return {name: content for name, content in files_on_disk(workdir).items() if name.endswith('.pdf')}

    def answer_late(_request):
        wait_until(lambda: 'Week 1/Talk.pdf' in pdf_files())
        return Response(b'new', content_type='application/pdf')

    with HTTPServer(host='127.0.0.1', threaded=True) as site:
        site.expect_request('/old.pdf').respond_with_data(b'old', content_type='application/pdf')
        site.expect_request('/new.pdf').respond_with_data(b'new', content_type='application/pdf')
        site.expect_request('/late.pdf').respond_with_handler(answer_late)
        config, opts = load_configured(workdir, fake_moodle, download_linked_files=True, write_link=True)
        set_course(fake_moodle, Week_1=[url_activity(501, 'Talk', site.url_for('/old.pdf'))])
        sync(config, opts)
        changed_link = url_activity(501, 'Talk', site.url_for('/late.pdf'), MODIFIED + 50)
        set_course(fake_moodle, Week_1=[changed_link])
        kill_run(config, opts, 'opening')
        assert pdf_files() == {'Week 1/Talk_old.pdf': b'old'}
        set_course(fake_moodle, Week_1=[changed_link, url_activity(502, 'Talk', site.url_for('/new.pdf'))])

        _, failed = sync(config, opts)

    assert failed == []
    assert pdf_files() == {'Week 1/Talk.pdf': b'new', 'Week 1/Talk_01.pdf': b'new', 'Week 1/Talk_old.pdf': b'old'}
    names = {file.module_id: os.path.basename(file.saved_to) for file in stored_files(config, opts)}
    assert names == {501: 'Talk_01.pdf', 502: 'Talk.pdf'}
