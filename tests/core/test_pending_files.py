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
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.pending_files import add_pending_files
from moodle_dl.types import Course, File
from tests.conftest import changed_files, load_configured, run_cli, sync
from tests.fake_moodle import file_error, resource_module, section, unreadable_file_error

PDF = b'%PDF-1.4 notes\n'
CREATED = 1_700_000_000
KILL = """
import os, signal
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.task import Task
def kill(*_, **__): os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM))
"""


class Forum:
    "One post with an attachment and a picture per discussion"

    def __init__(self, site, posts):
        self.site = site
        self.subjects = {number: f'Task {number}' for number in range(1, posts + 1)}
        self.modified = {number: CREATED + number for number in self.subjects}
        site.ws['mod_forum_get_forums_by_courses'] = [{'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions'}]
        site.ws['mod_forum_get_forum_discussions'] = self._list_discussions
        site.ws['mod_forum_get_discussion_posts'] = lambda form: json.loads(
            json.dumps({'posts': [self._post(int(form['discussionid']))]})
        )
        site.add_course(
            101, 'Linear Algebra', [section(11, 'Week 1', [{'id': 601, 'name': 'Questions', 'modname': 'forum'}])]
        )
        for number in self.subjects:
            site.add_file(self.attachment(number), PDF)
            site.add_file(self.picture(number), b'picture')

    @staticmethod
    def attachment(number):
        return f'33/mod_forum/attachment/{number}/{number}.pdf'

    @staticmethod
    def picture(number):
        return f'33/mod_forum/post/{number}/{number}.png'

    def _list_discussions(self, form):
        if form['page'] != '0':
            return {'discussions': []}
        numbers = sorted(self.subjects, key=self.modified.get, reverse=True)
        return {
            'discussions': [
                {
                    'discussion': number,
                    'subject': self.subjects[number],
                    'timemodified': self.modified[number],
                    'created': CREATED,
                }
                for number in numbers
            ]
        }

    def _post(self, number):
        path = self.attachment(number)
        attachment = {'filename': f'{number}.pdf', 'filepath': '/', 'filesize': len(PDF), 'timemodified': 1}
        return {
            'id': number,
            'urls': {'view': f'{self.site.base_url}mod/forum/discuss.php?d={number}#p{number}'},
            'message': f'<img src="{self.site.base_url}webservice/pluginfile.php/{self.picture(number)}">',
            'timecreated': CREATED + number,
            'attachments': [{**attachment, 'url': f'{self.site.base_url}webservice/pluginfile.php/{path}'}],
        }


@pytest.fixture
def configured(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle, download_forums=True)
    opts.max_parallel_downloads = 1
    return config, opts


def names(workdir):
    return sorted(path.name for path in (workdir / 'Linear Algebra').rglob('*') if path.is_file())


def complete(forum):
    return sorted(
        name for number in forum.subjects for name in (f'[{number}] Unknown.md', f'{number}.pdf', f'{number}.png')
    )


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

    FakeDownloadService(changes, config, opts, database).run()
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


def test_many_notes_are_compared_quickly(configured):
    config, opts = configured
    database = StateRecorder(config, opts)
    moodle_url = config.get_moodle_URL()

    def build_files():
        return [
            File(
                module_id=601,
                section_name='Week 1',
                section_id=11,
                module_name='Questions',
                content_filepath=f'Task {number}',
                content_filename=f'{number}.pdf',
                content_fileurl=f'{moodle_url.url_base}webservice/pluginfile.php/33/mod_forum/attachment/{number}/a.pdf',
                content_filesize=5,
                content_timemodified=1,
                module_modname='forum',
                content_type='forum_file',
                content_isexternalfile=False,
            )
            for number in range(5000)
        ]

    database.store_pending_files((101, file) for file in build_files())
    course = Course(101, 'Linear Algebra', build_files()[:2500])
    start = time.monotonic()

    changes = add_pending_files([course], [course], database, config, moodle_url)

    # It takes less than a second. Comparing each note with each file takes more than half a minute.
    assert time.monotonic() - start < 15
    assert len(changes[0].files) == 5000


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
