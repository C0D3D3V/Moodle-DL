"""
A run is killed, or loses its power, while it replaces a file by its new version. The next run gives both versions their
names, and a file of the student stays. Everything here is about moodle_dl/downloader/crash_cleanup.py.
"""

import asyncio
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest
from pytest_httpserver import HTTPServer
from werkzeug import Response

from moodle_dl.core.sync import find_changes
from moodle_dl.database import StateRecorder
from moodle_dl.downloader import crash_cleanup, file_work
from moodle_dl.downloader.external_program import ExternalProgram
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.downloader.guarded_clients import GuardedYoutubeDL
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.types import DownloadSkippedError, MovedFile
from moodle_dl.utils import PathTools
from tests.conftest import changed_files, load_configured, run_cli, sync
from tests.core.test_foreign_files import NEW_VIDEO, OPTIONS_THAT_WRITE_OVER_A_FILE
from tests.core.test_moved_files import MODIFIED, files_on_disk, resource, set_course, url_activity
from tests.core.test_renamed_activities import OPTIONS, Course
from tests.core.test_stopped_writes import (  # noqa: F401
    CONTENT,
    WAYS,
    HeldUp,
    changed_fixture,
    check_next_run,
    fail_to_write,
    held_up_fixture,
    hold_up_files,
    known_versions,
    lecture_fixture,
    modules_of,
    name_on_disk,
    path_of_old_video,
    stop_run,
    stored_files,
    stored_video,
    videos,
    with_old_versions,
)
from tests.fake_forum import KILL
from tests.waiting import wait_until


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
    patch.setattr(crash_cleanup, 'flush_to_disk', lambda _path: held_up.wait())


def check_old_versions(config, opts, old_files):
    "The list of outdated copies names them, with their content."
    old_entries = changed_files(StateRecorder(config, opts).get_old_files())
    found = {name_on_disk(entry.saved_to): Path(entry.saved_to).read_bytes() for entry in old_entries}
    assert found == {os.path.basename(path): content for path, content in with_old_versions(old_files).items()}


@pytest.mark.parametrize('moment', ['opening', 'writing'])
@pytest.mark.parametrize('way', WAYS)
def test_the_database_names_the_old_version_while_a_stopped_run_waits(
    workdir, changed, monkeypatch, held_up, way, moment
):
    config, opts = changed(way)
    old_files = files_on_disk(workdir)
    known = []
    hold_up_files(monkeypatch, held_up, moment)

    asyncio.run(stop_run(config, opts, held_up, lambda: known.append(known_versions(config, opts))))

    assert known == [{os.path.basename(path): content for path, content in with_old_versions(old_files).items()}]


@pytest.mark.parametrize('way', ['yt-dlp', 'an external program'])
def test_the_database_names_the_old_video_while_a_stopped_run_waits(workdir, lecture, monkeypatch, held_up, way):
    _site, config, opts = lecture
    [(name, old_video)] = videos(workdir).items()
    known = []

    def work_without_looking_at_the_wish(*_):
        held_up.wait()
        raise DownloadSkippedError()

    if way == 'yt-dlp':
        monkeypatch.setattr(GuardedYoutubeDL, 'download', work_without_looking_at_the_wish)
    else:
        config.set_property('external_file_downloaders', {'127.0.0.1': f'"{sys.executable}" %U'.replace('\\', '/')})
        monkeypatch.setattr(ExternalProgram, '_run_until_end', work_without_looking_at_the_wish)

    asyncio.run(stop_run(config, opts, held_up, lambda: known.append(known_versions(config, opts))))

    assert known == [{name.replace('.mp4', '_old.mp4'): old_video}]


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
            (StateRecorder, 'store_path_of_old_version'),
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


@pytest.mark.parametrize('locked_from', ['the rename', 'the way back'])
def test_a_locked_database_still_names_the_old_version(workdir, changed, monkeypatch, locked_from):
    config, opts = changed('file')
    store_new_path = StateRecorder.store_path_of_old_version
    stored = []

    def store_until_locked(database, file, first_path=None):
        if locked_from == 'the rename' or stored:
            raise sqlite3.OperationalError('database is locked')
        stored.append(file.saved_to)
        store_new_path(database, file, first_path)

    with monkeypatch.context() as patch:
        patch.setattr(StateRecorder, 'store_path_of_old_version', store_until_locked)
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
        store_new_path = StateRecorder.store_path_of_old_version

        def is_locked_at_first(*args):
            if len(moves) == 1:
                raise sqlite3.OperationalError('database is locked')
            store_new_path(*args)

        patch.setattr(StateRecorder, 'store_path_of_old_version', is_locked_at_first)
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


@pytest.mark.parametrize('content', [b'my notes', b'my notes' * 100_000, b'new' * 1000, b''], ids=len)
@pytest.mark.parametrize('options', [{}, *OPTIONS_THAT_WRITE_OVER_A_FILE], ids=str)
def test_a_file_of_the_student_at_the_first_path_of_a_video_stays(workdir, lecture, kill_run, options, content):
    site, config, opts = lecture
    config.set_property('yt_dlp_options', options)
    [(name, old_video)] = videos(workdir).items()
    path = path_of_old_video(workdir)
    kill_run(config, opts, hold_up=send_half(site))
    path.write_bytes(content)
    site.expect_request('/lecture.mp4').respond_with_data(NEW_VIDEO, content_type='video/mp4')

    _, failed = sync(config, opts)

    assert failed == []
    own_file = {} if NEW_VIDEO.startswith(content) else {f'{path.stem}_old_01.mp4': content}
    assert videos(workdir) == {name: NEW_VIDEO, f'{path.stem}_old.mp4': old_video} | own_file
    assert os.path.basename(stored_video(config, opts)) == name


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


def test_changed_page_of_a_renamed_activity_gets_its_name_after_a_killed_run(workdir, fake_moodle, monkeypatch):
    configured = load_configured(workdir, fake_moodle, **OPTIONS)
    course = Course(fake_moodle)
    course.add(503, course.page)
    sync(*configured)
    old_page = files_on_disk(workdir)['Week 1/Essay/Essay.html']
    course.page_time = MODIFIED + 100
    course.rename(503, 'Renamed')
    kill_in_the_middle = f"""{KILL}
async def write_half(task, text):
    with open(task.file.saved_to, 'w', encoding='utf-8', newline='') as file:
        file.write(text[:len(text) // 2])
    kill()
Task._write_text_unchanged = write_half"""
    assert run_cli('--path', str(workdir), prepare=kill_in_the_middle).returncode != 0
    assert files_on_disk(workdir)['Week 1/Renamed/Renamed_old.html'] == old_page

    save_file, moves = StateRecorder.save_file, []

    def note_move(*args):
        moves.append(args[-1])
        save_file(*args)

    monkeypatch.setattr(StateRecorder, 'save_file', note_move)
    _, failed = sync(*configured)

    assert failed == []
    files = files_on_disk(workdir)
    assert sorted(files) == [
        'Week 1/Renamed/Page intro.md',
        'Week 1/Renamed/Renamed.html',
        'Week 1/Renamed/Renamed_old.html',
        'Week 1/Renamed/plot.png',
    ]
    assert files['Week 1/Renamed/Renamed_old.html'] == old_page
    assert files['Week 1/Renamed/Renamed.html'].endswith(old_page[-20:])
    # Links in other pages follow it.
    week = workdir / 'Linear Algebra' / 'Week 1'
    assert MovedFile(str(week / 'Essay' / 'Essay.html'), str(week / 'Renamed' / 'Renamed.html')) in moves
