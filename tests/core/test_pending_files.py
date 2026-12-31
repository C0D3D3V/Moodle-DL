"""Files that Moodle lists only once, like those of forum posts, arrive also after a failed, stopped or killed run."""

import asyncio
import json
import re
import sqlite3
import time
from pathlib import Path

import pytest
from pytest_httpserver import HTTPServer
from werkzeug import Response

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.file_naming import FileNaming
from moodle_dl.moodle.always_skip import always_skip_key
from moodle_dl.moodle.former_addresses import find_former_addresses
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.moved_addresses import MovedAddresses
from moodle_dl.moodle.pending_files import add_pending_files, note_files_listed_only_once
from moodle_dl.types import Course, File
from tests.conftest import changed_files, load_configured, run_cli, sync
from tests.fake_forum import CREATED, KILL, PDF, Forum, complete, names
from tests.fake_moodle import file_error, resource_module, section, unreadable_file_error
from tests.run_time import SHORT, TIMES_LONGER, check_that_work_grows_with_length


@pytest.fixture
def configured(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle, download_forums=True)
    opts.max_parallel_downloads = 1
    return config, opts


def file_requests(site):
    return [request for request in site.requests if 'pluginfile.php' in request]


@pytest.mark.parametrize(
    'error', [unreadable_file_error('1.pdf'), Response('x', 500), file_error('filenotfound', status=404)]
)
@pytest.mark.parametrize('kind', ['attachment', 'picture'])
def test_file_of_a_post_that_failed_once_arrives(workdir, fake_moodle, configured, error, kind, monkeypatch):
    forum = Forum(fake_moodle, 3)
    fake_moodle.file_errors[getattr(forum, kind)(1)] = error
    sync(*configured)
    fake_moodle.file_errors.clear()
    let_days_pass(monkeypatch, 8)

    _, failed = sync(*configured)
    calls = len(fake_moodle.calls_of('mod_forum_get_discussion_posts'))
    changes, _ = sync(*configured)

    assert failed == []
    assert changes == []
    assert calls == 3
    assert names(workdir) == complete(forum)


def let_days_pass(monkeypatch, days):
    now = time.time()
    monkeypatch.setattr(time, 'time', lambda: now + days * 24 * 60 * 60)


@pytest.mark.parametrize('error', [file_error('sitemaintenance'), file_error('dbconnectionfailed')])
def test_stopped_run_loses_no_file_of_a_forum(workdir, fake_moodle, configured, monkeypatch, error):
    monkeypatch.setattr(asyncio, 'sleep', lambda _seconds, sleep=asyncio.sleep: sleep(0.01))
    forum = Forum(fake_moodle, 30)
    fake_moodle.file_errors[''] = error
    sync(*configured)
    fake_moodle.file_errors.clear()

    _, failed = sync(*configured)
    changes, _ = sync(*configured)

    assert failed == []
    assert changes == []
    assert names(workdir) == complete(forum)


@pytest.mark.parametrize(
    'kill_at',
    [
        'StateRecorder.store_pending_files = kill',
        'Task.run = kill',
        'Task.download_url = kill',
        'save, saved = StateRecorder.save_file, []\n'
        'def save_five(*args):\n    save(*args); saved.append(1)\n    if len(saved) == 5: kill()\n'
        'StateRecorder.save_file = save_five',
    ],
    ids=['before the first download', 'after the note', 'first download', 'after five files'],
)
def test_killed_run_loses_no_file_or_text_of_a_forum(workdir, fake_moodle, configured, kill_at):
    forum = Forum(fake_moodle, 10)

    killed = run_cli('--path', str(workdir), prepare=KILL + kill_at)
    _, failed = sync(*configured)
    changes, _ = sync(*configured)

    assert killed.returncode not in (0, 1)
    assert failed == []
    assert changes == []
    entries = changed_files(StateRecorder(*configured).get_stored_files())
    assert len(entries) == len(complete(forum))
    assert all(Path(entry.saved_to).stat().st_size > 0 for entry in entries)
    contents = {entry.content_filename: Path(entry.saved_to).read_text('utf-8') for entry in entries}
    # The unfinished file of the killed run keeps its name.
    assert re.search(r'\(10(_01)?\.png\)', contents['[10] Unknown'])


def test_file_that_stays_gone_costs_one_small_request_a_week(workdir, fake_moodle, configured, monkeypatch):
    forum = Forum(fake_moodle, 3)
    fake_moodle.file_errors[forum.attachment(1)] = file_error('filenotfound', status=404)
    _, first_failed = sync(*configured)
    _, second_failed = sync(*configured)
    fake_moodle.requests.clear()
    fake_moodle.calls.clear()

    changes, _ = sync(*configured)

    assert (len(first_failed), len(second_failed)) == (1, 0)
    assert changes == []
    assert file_requests(fake_moodle) == []
    assert len(fake_moodle.calls_of('mod_forum_get_forum_discussions')) == 1
    assert fake_moodle.calls_of('mod_forum_get_discussion_posts') == []

    let_days_pass(monkeypatch, 8)
    _, failed = sync(*configured)

    assert failed == []
    assert len(file_requests(fake_moodle)) == 1


def test_discussion_that_is_listed_again_under_another_name_gives_no_second_copy(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    fake_moodle.file_errors[forum.attachment(1)] = unreadable_file_error('1.pdf')
    sync(*configured)
    fake_moodle.file_errors.clear()
    forum.subjects[1] = 'Renamed'
    forum.modified[1] += 100

    sync(*configured)
    changes, _ = sync(*configured)

    assert changes == []
    assert [path.parent.name for path in workdir.rglob('1*.pdf')] == ['23-11-14 Renamed']


def test_pending_file_waits_while_forums_are_switched_off(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    fake_moodle.file_errors[forum.attachment(1)] = unreadable_file_error('1.pdf')
    sync(*configured)
    fake_moodle.file_errors.clear()

    sync(*load_configured(workdir, fake_moodle, download_forums=False))

    assert '1.pdf' not in names(workdir)

    sync(*configured)

    assert names(workdir) == complete(forum)


def test_pending_file_is_known_after_a_run_without_downloads(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    fake_moodle.file_errors[forum.attachment(1)] = unreadable_file_error('1.pdf')
    sync(*configured)
    database = StateRecorder(*configured)
    config, opts = configured
    changes = asyncio.run(MoodleService(config, opts).fetch_state(database))

    asyncio.run(FakeDownloadService(changes, config, opts, database).run())
    changes, _ = sync(*configured)

    assert changes == []


def test_damaged_note_does_not_stop_the_sync(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    fake_moodle.file_errors[forum.attachment(1)] = unreadable_file_error('1.pdf')
    fake_moodle.file_errors[forum.attachment(2)] = unreadable_file_error('2.pdf')
    sync(*configured)
    fake_moodle.file_errors.clear()
    with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
        connection.execute(
            "UPDATE pending_files SET content = '{' WHERE pending_id = (SELECT MIN(pending_id) FROM pending_files)"
        )
    connection.close()

    sync(*configured)

    assert len([name for name in names(workdir) if name.endswith('.pdf')]) == 1


def test_killed_run_loses_no_event_of_the_calendar(workdir, fake_moodle):
    configured = load_configured(workdir, fake_moodle, download_calendars=True)
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])
    # The next run asks for events that begin after the last change of a saved one.
    events = [
        {'name': f'Exam {n}', 'courseid': 101, 'timestart': CREATED + n, 'timemodified': CREATED + 1000 - n}
        for n in range(10)
    ]
    fake_moodle.ws['core_calendar_get_calendar_events'] = lambda form: {
        'events': [event for event in events if event['timestart'] >= int(form['options[timestart]'])]
    }
    kill_at = 'save = StateRecorder.save_file\ndef save_one(*args):\n    save(*args); kill()\n'

    run_cli('--path', str(workdir), prepare=KILL + kill_at + 'StateRecorder.save_file = save_one')
    sync(*configured)
    changes, _ = sync(*configured)

    assert changes == []
    entries = changed_files(StateRecorder(*configured).get_stored_files())
    assert {re.sub('.* ', '', entry.content_filename) for entry in entries} == {str(n) for n in range(10)}
    assert len(entries) == 10


def test_file_that_is_always_listed_needs_no_note(workdir, fake_moodle):
    configured = load_configured(workdir, fake_moodle)
    url = f'{fake_moodle.base_url}webservice/pluginfile.php/42/mod_resource/content/1/a.pdf'
    module = resource_module(501, 'A', url, 'a.pdf', 9, 1)
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [module])])

    sync(*configured)

    assert StateRecorder(*configured).get_pending_files() == []


def notes(configured):
    return StateRecorder(*configured).get_pending_files()


def contents_of(workdir, pattern):
    return sorted(path.read_text('utf-8') for path in (workdir / 'Linear Algebra').rglob(pattern))


def add_to_posts(forum, html):
    build_post = forum._post

    def build_longer_post(number):
        post = build_post(number)
        return {**post, 'message': post['message'] + html}

    forum._post = build_longer_post


def test_same_link_in_several_posts_arrives_once_in_each(workdir, fake_moodle):
    configured = load_configured(
        workdir, fake_moodle, download_forums=True, download_links_in_descriptions=True, download_linked_files=True
    )
    forum = Forum(fake_moodle, 3)
    is_away = [True]
    with HTTPServer(host='127.0.0.1', port=0) as other_site:

        def answer(_request):
            # A HEAD request with this status is tried again in the next run.
            return Response(status=429) if is_away else Response(PDF, content_type='application/pdf')

        other_site.expect_request(re.compile('.*')).respond_with_handler(answer)
        add_to_posts(forum, f'<a href="{other_site.url_for("/slides.pdf")}">Slides</a>')
        failures = [len(sync(*configured)[1]) for _ in range(2)]
        is_away.clear()
        # Moodle lists one of the posts again.
        forum.modified[1] += 100

        _, failed = sync(*configured)
        changes, _ = sync(*configured)

    assert failures == [3, 3]
    assert failed == []
    assert changes == []
    folders = [path.parent.name for path in workdir.rglob('*slides*.pdf')]
    assert sorted(folders) == ['23-11-14 Task 1', '23-11-14 Task 2', '23-11-14 Task 3']


def test_same_link_in_several_posts_arrives_once_in_each_after_a_kill(workdir, fake_moodle):
    configured = load_configured(
        workdir, fake_moodle, download_forums=True, download_links_in_descriptions=True, write_link=True
    )
    add_to_posts(Forum(fake_moodle, 3), '<a href="https://example.invalid/slides">Slides</a>')
    run_cli('--path', str(workdir), prepare=KILL + 'Task.run = kill')

    sync(*configured)
    changes, _ = sync(*configured)

    assert changes == []
    assert notes(configured) == []
    links = [
        entry
        for entry in changed_files(StateRecorder(*configured).get_stored_files())
        if 'invalid' in entry.content_filename
    ]
    assert len({entry.content_filepath for entry in links}) == len(links) == 3


@pytest.mark.parametrize('listed_again', [['A', 'B'], ['B'], []])
def test_events_with_the_same_time_and_name_arrive_once_each(workdir, fake_moodle, listed_again):
    configured = load_configured(workdir, fake_moodle, download_calendars=True)
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])
    listed = ['A', 'B']
    fake_moodle.ws['core_calendar_get_calendar_events'] = lambda _form: {
        'events': [
            {'name': 'Exam', 'description': f'group {n}', 'courseid': 101, 'timestart': CREATED, 'timemodified': 1}
            for n in listed
        ]
    }
    run_cli('--path', str(workdir), prepare=KILL + 'Task.run = kill')
    assert len(notes(configured)) == 2
    listed[:] = listed_again

    sync(*configured)
    listed.clear()
    changes, _ = sync(*configured)

    assert changes == []
    assert notes(configured) == []
    assert sorted(re.search('group .', content)[0] for content in contents_of(workdir, '*Exam*')) == [
        'group A',
        'group B',
    ]


def test_edited_post_arrives_once_after_a_kill(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    sync(*configured)
    add_to_posts(forum, 'edited')
    # An edited post has the time of its creation, and only its discussion is newer.
    forum.modified[1] += 500
    run_cli('--path', str(workdir), prepare=KILL + 'Task.run = kill')
    forum.modified[1] = CREATED

    changes, _ = sync(*configured)
    next_changes, _ = sync(*configured)

    assert [file.modified for file in changed_files(changes)] == [True]
    assert next_changes == []
    assert ['edited' in content for content in contents_of(workdir, '*Unknown*.md')].count(True) == 1
    assert len(contents_of(workdir, '*Unknown*.md')) == 2


def test_noted_version_of_a_removed_entry_is_a_new_file(workdir, fake_moodle, configured):
    # The second post keeps the first one from being listed again.
    forum = Forum(fake_moodle, 2)
    sync(*configured)
    add_to_posts(forum, 'edited')
    forum.modified[1] += 500
    run_cli('--path', str(workdir), prepare=KILL + 'Task.run = kill')
    forum.modified[1] = CREATED
    database = StateRecorder(*configured)
    (entry,) = [file for file in changed_files(database.get_stored_files()) if file.content_filename.startswith('[1]')]
    database.batch_delete_files_from_db([entry])

    changes, _ = sync(*configured)

    assert [file.modified for file in changed_files(changes)] == [False]


def test_moved_file_needs_its_note_only_once(workdir, fake_moodle):
    configured = load_configured(workdir, fake_moodle, download_forums=True)
    path = '33/mod_forum/introattachment/0/rules.pdf'
    intro_file = {'filename': 'rules.pdf', 'filepath': '/', 'filesize': len(PDF), 'timemodified': 1}
    Forum(fake_moodle, 1)
    forum = {'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions'}
    forum['introfiles'] = [{**intro_file, 'fileurl': fake_moodle.add_file(path, PDF)}]
    fake_moodle.ws['mod_forum_get_forums_by_courses'] = lambda _form: json.loads(json.dumps([forum]))
    sync(*configured)
    fake_moodle.course_contents[101][0]['name'] = 'Week 2'

    changes, failed = sync(*configured)

    assert failed == []
    assert any(file.moved for file in changed_files(changes))
    assert notes(configured) == []


def test_text_that_moodle_shows_in_its_old_form_again_stays(workdir, fake_moodle):
    configured = load_configured(workdir, fake_moodle, download_forums=True, download_descriptions=True)
    Forum(fake_moodle, 1)
    forum = {'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions', 'intro': 'first'}
    fake_moodle.ws['mod_forum_get_forums_by_courses'] = lambda _form: [dict(forum)]
    sync(*configured)
    forum['intro'] = 'second'
    run_cli('--path', str(workdir), prepare=KILL + 'Task.run = kill')
    forum['intro'] = 'first'

    changes, _ = sync(*configured)

    assert changes == []
    assert notes(configured) == []
    assert contents_of(workdir, 'Forum intro*') == ['first']


def test_picture_of_an_intro_follows_its_text(workdir, fake_moodle):
    load_configured(workdir, fake_moodle, download_forums=True, download_descriptions=True)
    fake_moodle.add_file('33/mod_forum/intro/a.png', b'picture')
    Forum(fake_moodle, 1)
    picture = f'<img src="{fake_moodle.base_url}pluginfile.php/33/mod_forum/intro/a.png">'
    forum = {'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions', 'intro': picture}
    fake_moodle.ws['mod_forum_get_forums_by_courses'] = lambda _form: [dict(forum)]
    run_cli('--path', str(workdir), prepare=KILL + 'Task.run = kill')
    forum['intro'] = ''

    sync(*load_configured(workdir, fake_moodle, download_forums=True, download_descriptions=False))

    assert 'a.png' not in names(workdir)


def move_notes_to(configured, old_address, new_address):
    with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
        connection.execute('UPDATE pending_files SET content = REPLACE(content, ?, ?)', (old_address, new_address))
    connection.close()


def test_note_sends_no_token_to_an_old_site(workdir, fake_moodle, configured, caplog):
    forum = Forum(fake_moodle, 1)
    fake_moodle.file_errors[forum.attachment(1)] = unreadable_file_error('1.pdf')
    sync(*configured)
    fake_moodle.file_errors.clear()
    with HTTPServer(host='127.0.0.1', port=0) as old_site:
        old_site.expect_request(re.compile('.*')).respond_with_data(PDF)
        move_notes_to(configured, fake_moodle.base_url, old_site.url_for('/'))

        _, failed = sync(*configured)

        assert old_site.log == []
    assert failed == []
    assert '1 files of earlier runs are skipped' in caplog.text


def test_file_that_the_new_address_of_the_site_lists_arrives_once(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    fake_moodle.file_errors[forum.attachment(1)] = unreadable_file_error('1.pdf')
    sync(*configured)
    fake_moodle.file_errors.clear()
    move_notes_to(configured, fake_moodle.base_url, 'https://old.invalid/')
    forum.modified[1] += 100

    sync(*configured)

    assert notes(configured) == []
    assert names(workdir) == complete(forum)


def test_note_of_a_course_that_is_not_listed_waits(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    run_cli('--path', str(workdir), prepare=KILL + 'Task.run = kill')
    courses = list(fake_moodle.ws['core_enrol_get_users_courses'])
    fake_moodle.ws['core_enrol_get_users_courses'] = []

    sync(*configured)

    assert len(notes(configured)) == 3

    fake_moodle.ws['core_enrol_get_users_courses'] = courses
    sync(*configured)

    assert names(workdir) == complete(forum)


@pytest.mark.parametrize(
    'damage', ["'{'", "REPLACE(content, '\"module_modname\"', '\"x\"')", "'[]'", "REPLACE(content, '\"forum\"', '1')"]
)
def test_damaged_note_is_removed(workdir, fake_moodle, configured, damage):
    forum = Forum(fake_moodle, 1)
    fake_moodle.file_errors[forum.attachment(1)] = unreadable_file_error('1.pdf')
    sync(*configured)
    with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
        connection.execute(f'UPDATE pending_files SET content = {damage}')
    connection.close()

    _, failed = sync(*configured)

    assert failed == []
    with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
        assert connection.execute('SELECT COUNT(*) FROM pending_files').fetchone() == (0,)
    connection.close()


def test_repaired_file_gets_no_note(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    sync(*configured)
    (path,) = workdir.rglob('1.pdf')
    path.write_bytes(unreadable_file_error('1.pdf').get_data())
    with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
        connection.execute('DROP TABLE IF EXISTS saved_error_answers')
    connection.close()
    fake_moodle.file_errors[forum.attachment(1)] = unreadable_file_error('1.pdf')

    _, failed = sync(*configured)

    assert len(failed) == 1
    assert notes(configured) == []


def test_many_notes_are_compared_quickly(tmp_path, fake_moodle):
    def build_files(count):
        return [
            File(
                module_id=601,
                section_name='Week 1',
                section_id=11,
                module_name='Questions',
                content_filepath=f'Task {number}',
                content_filename=f'{number}.pdf',
                content_fileurl=f'{fake_moodle.base_url}webservice/pluginfile.php/33/mod_forum/attachment/{number}/a.pdf',
                content_filesize=5,
                content_timemodified=1,
                module_modname='forum',
                content_type='forum_file',
                content_isexternalfile=False,
            )
            for number in range(count)
        ]

    runs = {}
    for length in (SHORT, SHORT * TIMES_LONGER):
        folder = tmp_path / str(length)
        folder.mkdir()
        config, opts = load_configured(folder, fake_moodle, download_forums=True)
        files = build_files(length // 20)
        database = StateRecorder(config, opts)
        database.store_pending_files((101, file) for file in files)
        runs[length] = (config, database, files)

    def compare(length):
        config, database, files = runs[length]
        moodle_url = config.get_moodle_URL()
        course = Course(101, 'Linear Algebra', files[: len(files) // 2], naming=FileNaming(restricted=False))
        changes = add_pending_files(
            [course],
            [course],
            database,
            config,
            moodle_url,
            MovedAddresses(find_former_addresses(moodle_url, {}, [], {})),
        )
        assert len(changes[0].files) == len(files)

    check_that_work_grows_with_length(compare)


@pytest.mark.parametrize('missing_group', ['A', 'B'])
def test_second_event_with_the_same_time_and_name_arrives_after_a_kill_between_them(
    workdir, fake_moodle, missing_group
):
    configured = load_configured(workdir, fake_moodle, download_calendars=True)
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])
    groups = ['B', 'A'] if missing_group == 'A' else ['A', 'B']
    fake_moodle.ws['core_calendar_get_calendar_events'] = {
        'events': [
            {'name': 'Exam', 'description': f'group {n}', 'courseid': 101, 'timestart': CREATED, 'timemodified': 1}
            for n in groups
        ]
    }
    kill_after_one = 'save = StateRecorder.save_file\ndef save_one(*args):\n    save(*args); kill()\n'
    run_cli('--path', str(workdir), prepare=KILL + kill_after_one + 'StateRecorder.save_file = save_one')
    assert len(notes(configured)) == 1

    sync(*configured)
    changes, _ = sync(*configured)

    assert changes == []
    assert notes(configured) == []
    entries = changed_files(StateRecorder(*configured).get_stored_files())
    saved_groups = [re.search('group .', Path(entry.saved_to).read_text('utf-8'))[0] for entry in entries]
    assert sorted(saved_groups) == ['group A', 'group B']


@pytest.mark.parametrize('field', ['fileurl', 'type'])
@pytest.mark.parametrize('value', [['x'], {'x': 1}])
def test_wrongly_typed_answer_of_another_activity_costs_one_file(workdir, fake_moodle, configured, field, value):
    forum = Forum(fake_moodle, 1)
    fake_moodle.file_errors[forum.attachment(1)] = unreadable_file_error('1.pdf')
    sync(*configured)
    fake_moodle.file_errors.clear()
    url = fake_moodle.add_file('42/mod_resource/content/1/a.pdf', PDF)
    module = resource_module(501, 'A', url, 'a.pdf', len(PDF), 1)
    module['contents'][0][field] = value
    fake_moodle.course_contents[101][0]['modules'].append(module)

    _, failed = sync(*configured)

    assert [task.file.content_filename for task in failed] == ['a.pdf']
    assert '1.pdf' in names(workdir)


def sync_without(configured, skipped_names):
    "A run of the GUI in which the user skips these files. @return: The names of all files in its preview"
    config, opts = configured
    database = StateRecorder(config, opts)
    found = asyncio.run(MoodleService(config, opts).fetch_state(database, keep_always_skipped=True))
    skipped = [(course.id, file) for course in found for file in course.files if file.content_filename in skipped_names]
    listed = sorted(file.content_filename for file in changed_files(found))
    note_files_listed_only_once(skipped, database)
    for course in found:
        course.files = [file for file in course.files if file.content_filename not in skipped_names]
    asyncio.run(DownloadService(found, config, opts, database).run())
    return listed


# A post gets its ending .md with the download.
FILES_OF_POST_1 = ['1.pdf', '1.png', '[1] Unknown']


def test_skipped_files_of_a_post_are_found_until_they_are_downloaded(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    first = sync_without(configured, FILES_OF_POST_1)
    second = sync_without(configured, FILES_OF_POST_1)
    names_while_skipped = names(workdir)
    reported = {file.content_filename for file in changed_files(StateRecorder(*configured).changes_to_notify())}

    _, failed = sync(*configured)
    changes, _ = sync(*configured)

    assert len(first) == 6
    assert second == FILES_OF_POST_1
    assert not any('1' in name for name in names_while_skipped)
    assert set(FILES_OF_POST_1).isdisjoint(reported)
    assert failed == []
    assert changes == []
    assert names(workdir) == complete(forum)
    assert notes(configured) == []


def test_skipped_event_is_found_until_it_is_downloaded(workdir, fake_moodle):
    configured = load_configured(workdir, fake_moodle, download_calendars=True)
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])
    events = [{'name': f'Exam {n}', 'courseid': 101, 'timestart': CREATED + n * 60, 'timemodified': 1} for n in (1, 2)]
    fake_moodle.ws['core_calendar_get_calendar_events'] = lambda form: {
        'events': [event for event in events if event['timestart'] >= int(form['options[timestart]'])]
    }
    config, opts = configured
    listed = changed_files(asyncio.run(MoodleService(config, opts).fetch_state(StateRecorder(config, opts))))
    (skipped,) = (file.content_filename for file in listed if file.content_filename.endswith('Exam 1'))

    sync_without(configured, [skipped])
    second = sync_without(configured, [skipped])
    sync(*configured)
    changes, _ = sync(*configured)

    assert second == [skipped]
    assert changes == []
    entries = changed_files(StateRecorder(*configured).get_stored_files())
    assert sorted(entry.content_filename[-6:] for entry in entries) == ['Exam 1', 'Exam 2']


def test_skipped_files_without_a_download_are_found_once(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    config, opts = configured
    database = StateRecorder(config, opts)
    found = asyncio.run(MoodleService(config, opts).fetch_state(database, keep_always_skipped=True))
    note_files_listed_only_once(((course.id, file) for course in found for file in course.files), database)

    changes, failed = sync(*configured)

    assert failed == []
    assert len(changed_files(changes)) == 6
    assert names(workdir) == complete(forum)
    assert notes(configured) == []


def test_new_version_of_a_post_that_was_skipped_replaces_the_old_one(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    sync(*configured)
    post_of = forum._post
    forum._post = lambda number: {**post_of(number), 'message': f'Edited text {number}', 'timemodified': CREATED + 50}
    forum.modified = {number: CREATED + 50 + number for number in forum.subjects}

    first = sync_without(configured, ['[1] Unknown'])
    second = sync_without(configured, ['[1] Unknown'])
    text_while_skipped = contents_of(workdir, '[[]1] Unknown.md')
    sync(*configured)
    changes, _ = sync(*configured)

    assert first == ['[1] Unknown', '[2] Unknown']
    assert second == ['[1] Unknown']
    assert 'Edited' not in str(text_while_skipped)
    assert 'Edited text 1' in str(contents_of(workdir, '[[]1] Unknown.md'))
    assert changes == []
    stored = [file.content_filename for file in changed_files(StateRecorder(*configured).get_stored_files())]
    assert stored.count('[1] Unknown') == 1


@pytest.mark.parametrize('first_run', ['command line', 'GUI'])
def test_always_skipped_files_of_a_post_stay_known(workdir, fake_moodle, configured, first_run):
    forum = Forum(fake_moodle, 2)
    config, opts = configured
    found = asyncio.run(MoodleService(config, opts).fetch_state(StateRecorder(config, opts)))
    config.set_property(
        'always_skip_files',
        [
            always_skip_key(course.id, file)
            for course in found
            for file in course.files
            if file.content_filename in FILES_OF_POST_1
        ],
    )
    if first_run == 'GUI':
        sync_without(configured, FILES_OF_POST_1)
    else:
        sync(*configured)
    changes_of_the_command_line, _ = sync(*configured)
    names_while_skipped = names(workdir)
    in_the_preview = sync_without(configured, FILES_OF_POST_1)
    config.set_property('always_skip_files', [])

    sync(*configured)

    assert changes_of_the_command_line == []
    assert not any('1' in name for name in names_while_skipped)
    assert in_the_preview == FILES_OF_POST_1
    assert names(workdir) == complete(forum)


def test_always_skipped_post_that_was_edited_arrives_in_its_newest_version(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    config, opts = configured
    found = asyncio.run(MoodleService(config, opts).fetch_state(StateRecorder(config, opts)))
    (post,) = (file for file in changed_files(found) if file.content_filename == '[1] Unknown')
    config.set_property('always_skip_files', [always_skip_key(101, post)])
    sync(*configured)
    was_skipped = not contents_of(workdir, '[[]1] Unknown.md')
    post_of = forum._post
    forum._post = lambda number: {**post_of(number), 'message': 'Edited text', 'timemodified': CREATED + 50}
    forum.modified = {1: CREATED + 50, 2: CREATED + 50}
    sync(*configured)
    config.set_property('always_skip_files', [])
    # Moodle is asked only for newer posts.
    fake_moodle.ws['mod_forum_get_forum_discussions'] = {'discussions': []}

    sync(*configured)

    assert was_skipped
    assert ['Edited text' in text for text in contents_of(workdir, '[[]1] Unknown.md')] == [True]


def test_intro_of_a_forum_needs_no_note(workdir, fake_moodle):
    configured = load_configured(workdir, fake_moodle, download_forums=True, download_descriptions=True)
    forum = Forum(fake_moodle, 1)
    fake_moodle.ws['mod_forum_get_forums_by_courses'][0]['intro'] = 'Ask here'
    listed = sync_without(configured, ['Forum intro', *FILES_OF_POST_1])

    noted = {pending.file.content_filename for pending in notes(configured)}

    assert 'Forum intro' in listed
    assert noted == set(FILES_OF_POST_1)
    assert forum.subjects == {1: 'Task 1'}


def test_link_that_is_always_skipped_in_a_post_arrives_from_another_activity(workdir, fake_moodle):
    config, opts = load_configured(
        workdir, fake_moodle, download_forums=True, download_descriptions=True, download_links_in_descriptions=True
    )
    forum = Forum(fake_moodle, 1)
    link = '<a href="https://example.org/slides">Slides</a>'
    post_of = forum._post
    forum._post = lambda number: {**post_of(number), 'message': link}
    label = {'id': 700, 'name': 'Label', 'modname': 'label', 'description': link}
    activities = [{'id': 601, 'name': 'Questions', 'modname': 'forum'}, label]
    fake_moodle.course_contents[101] = [section(11, 'Week 1', activities)]
    found = changed_files(asyncio.run(MoodleService(config, opts).fetch_state(StateRecorder(config, opts))))
    (skipped,) = (file for file in found if file.content_type == 'description-url')
    config.set_property('always_skip_files', [always_skip_key(101, skipped)])

    for _ in range(3):
        sync(config, opts)

    stored = changed_files(StateRecorder(config, opts).get_stored_files())
    assert skipped.module_id == 601
    assert [file.module_id for file in stored if file.content_type == 'description-url'] == [700]
