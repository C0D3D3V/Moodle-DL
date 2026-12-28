"""A full sync finds what an older version missed, and brings nothing that the archive already has."""

import asyncio
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from werkzeug import Response

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.moodle.moodle_service import MoodleService
from tests.conftest import changed_files, load_configured, run_cli, store_link, sync
from tests.fake_forum import CREATED, KILL, PDF, Forum, complete, names
from tests.fake_moodle import moodle_error, section

LISTING = 'mod_forum_get_forum_discussions'
READING = 'mod_forum_get_discussion_posts'


@pytest.fixture
def configured(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_forums=True)


def full_sync(config, opts):
    return sync(config, replace(opts, full_sync=True))


def execute(configured, *statements):
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        for statement in statements:
            connection.execute(statement)
    connection.close()


def make_old_archive(site, configured, missing=('.pdf', '.png')):
    "Sync, and leave behind what an older version would have: no notes, and no trace of the missing files."
    sync(*configured)
    database = StateRecorder(*configured)
    lost = [
        entry for entry in changed_files(database.get_stored_files()) if entry.content_filename.endswith(tuple(missing))
    ]
    for entry in lost:
        Path(entry.saved_to).unlink()
    database.batch_delete_files_from_db(lost)
    execute(configured, 'UPDATE files SET notified = 1', 'DELETE FROM pending_files')
    site.calls.clear()
    site.requests.clear()


def reply(number, **fields):
    post = {'id': number, 'parentid': 1, 'urls': {}, 'message': f'reply {number}', 'timecreated': CREATED}
    return {**post, 'attachments': [], **fields}


def set_replies(forum, *replies):
    forum._posts = lambda number: [forum._post(number), *replies]


def change_posts(forum, change):
    build_post = forum._post
    forum._post = lambda number: change(number, build_post(number))


def names_of(changes):
    return sorted(file.content_filename for file in changed_files(changes))


def test_attachment_and_picture_of_old_posts_arrive(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 3)
    make_old_archive(fake_moodle, configured)
    sync(*configured)
    after_normal_sync = names(workdir)

    _, failed = full_sync(*configured)
    changes, _ = full_sync(*configured)

    assert not any(name.endswith(('.pdf', '.png')) for name in after_normal_sync)
    assert failed == []
    assert names(workdir) == complete(forum)
    assert changes == []
    assert fake_moodle.requests_that_log_a_view == []


def test_normal_sync_asks_for_no_more_than_before(fake_moodle, configured):
    Forum(fake_moodle, 3)
    full_sync(*configured)
    fake_moodle.calls.clear()

    sync(*configured)

    assert len(fake_moodle.calls_of(LISTING)) == 1
    assert fake_moodle.calls_of(READING) == []


def test_found_files_are_reported_like_new_ones(fake_moodle, configured):
    Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured)

    full_sync(*configured)

    assert names_of(StateRecorder(*configured).changes_to_notify()) == ['1.pdf', '1.png']


def test_new_archive_gets_everything_once(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)

    full_sync(*configured)
    changes, _ = sync(*configured)

    assert names(workdir) == complete(forum)
    assert changes == []


def test_file_that_the_student_deleted_does_not_come_back(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured, missing=['2.pdf'])
    for name in ('1.pdf', '1.png', '[[]1[]] Unknown.md'):
        (path,) = workdir.rglob(name)
        path.unlink()

    full_sync(*configured)

    assert names(workdir) == [name for name in complete(forum) if '1' not in name]


def test_files_of_a_course_that_was_away_arrive_only_if_they_are_gone(workdir, fake_moodle):
    configured = load_configured(workdir, fake_moodle, download_forums=True, download_descriptions=True)
    forum = Forum(fake_moodle, 2)
    fake_moodle.ws['mod_forum_get_forums_by_courses'][0]['intro'] = 'Ask here'
    sync(*configured)
    execute(configured, 'UPDATE files SET deleted = 1')
    for name in ('2.pdf', '2.png'):
        (path,) = workdir.rglob(name)
        path.unlink()

    changes, _ = full_sync(*configured)

    # The intro is listed in each sync and arrives again like the files of other activities.
    assert names_of(changes) == ['2.pdf', '2.png', 'Forum intro']
    assert [name for name in names(workdir) if 'intro' not in name] == complete(forum)


@pytest.mark.parametrize('restricted', [False, True])
def test_new_names_of_author_discussion_forum_and_section_give_no_second_copy(workdir, fake_moodle, restricted):
    configured = load_configured(workdir, fake_moodle, download_forums=True, restricted_filenames=restricted)
    forum = Forum(fake_moodle, 1)
    # Without Latin letters, a restricted name is only the number.
    change_posts(forum, lambda _n, post: {**post, 'author': {'fullname': '\u0418\u0432\u0430\u043d'}})
    make_old_archive(fake_moodle, configured, missing=['.png'])
    before = {path for path in workdir.rglob('*') if path.suffix in ('.md', '.pdf')}
    forum.subjects[1] = 'Renamed'
    fake_moodle.course_contents[101][0]['name'] = 'Week 2'
    fake_moodle.course_contents[101][0]['modules'][0]['name'] = 'FAQ'
    change_posts(forum, lambda _n, post: {**post, 'author': {'fullname': 'Ada'}})

    changes, _ = full_sync(*configured)
    next_changes, _ = full_sync(*configured)

    assert names_of(changes) == ['1.png']
    assert next_changes == []
    assert {path for path in workdir.rglob('*') if path.suffix in ('.md', '.pdf')} == before


def test_forum_that_left_the_course_page_keeps_its_posts(workdir, fake_moodle, configured):
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured, missing=[])
    fake_moodle.course_contents[101] = [section(11, 'Week 1', [])]

    changes, _ = full_sync(*configured)

    assert changes == []


def test_edited_old_post_keeps_its_old_version(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured, missing=[])
    change_posts(forum, lambda _n, post: {**post, 'message': 'edited', 'author': {'fullname': 'Ada'}})

    changes, _ = full_sync(*configured)
    next_changes, _ = full_sync(*configured)

    assert [file.modified for file in changed_files(changes)] == [True]
    assert next_changes == []
    contents = [path.read_text('utf-8') for path in workdir.rglob('*Unknown*.md')]
    assert ['edited' in content for content in sorted(contents)].count(True) == 1
    assert len(contents) == 2


@pytest.mark.parametrize('stored_hash', ['hash', 'NULL'])
def test_text_with_another_time_or_without_a_hash_is_no_change(fake_moodle, configured, stored_hash):
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured, missing=[])
    execute(
        configured,
        f"UPDATE files SET content_timemodified = 5, hash = {stored_hash} WHERE content_filename = '[1] Unknown'",
    )

    changes, _ = full_sync(*configured)

    assert changes == []


@pytest.mark.parametrize('name, time_of_text', [('1. Forum', 1), ('[1] Someone', 0)])
def test_other_saved_text_is_not_taken_for_the_post(fake_moodle, configured, name, time_of_text):
    "The description of a forum in 2.2, and the placeholder of a post that was hidden"
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured, missing=[])
    execute(
        configured,
        f"UPDATE files SET content_filename = '{name}', content_timemodified = {time_of_text}"
        " WHERE content_filename = '[1] Unknown'",
    )

    changes, _ = full_sync(*configured)

    assert names_of(changes) == ['[1] Unknown']


@pytest.mark.parametrize('modname, content', [('cookie_mod', b'[Desktop Entry]'), ('index_mod', b'picture')])
def test_what_an_older_version_saved_for_a_picture_is_no_second_copy(
    workdir, fake_moodle, configured, modname, content
):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured, missing=['.png'])
    address = f'{fake_moodle.base_url}webservice/pluginfile.php/{forum.picture(1)}'
    store_link(*configured, workdir, address, 'saved.png', content, f'{modname}-description-forum', module_id=601)

    full_sync(*configured)
    changes, _ = full_sync(*configured)

    assert changes == []
    assert [path.read_bytes() for path in workdir.rglob('*.png')].count(b'picture') == 1


def give_all_posts_one_folder(forum):
    forum.subjects = dict.fromkeys(forum.subjects, 'Same')

    def rename_attachment(_number, post):
        post['attachments'][0]['filename'] = 'a.pdf'
        return {**post, 'message': ''}

    change_posts(forum, rename_attachment)


@pytest.mark.parametrize('obstacle', [None, 'broken discussion', 'deleted post'])
def test_attachment_does_not_replace_another_one_with_the_same_name(workdir, fake_moodle, configured, obstacle):
    forum = Forum(fake_moodle, 2)
    give_all_posts_one_folder(forum)
    fake_moodle.add_file(forum.attachment(2), b'%PDF of the second post')
    make_old_archive(fake_moodle, configured, missing=[])
    (second,) = [
        entry
        for entry in changed_files(StateRecorder(*configured).get_stored_files())
        if 'attachment/2/' in entry.content_fileurl
    ]
    Path(second.saved_to).unlink()
    StateRecorder(*configured).batch_delete_files_from_db([second])
    if obstacle == 'broken discussion':
        answer = fake_moodle.ws[READING]
        fake_moodle.ws[READING] = lambda form: (
            moodle_error('invaliduser', 'x') if form['discussionid'] == '1' else answer(form)
        )
    elif obstacle == 'deleted post':
        change_posts(forum, lambda number, post: {**post, **PLACEHOLDER, 'attachments': []} if number == 1 else post)

    changes, _ = full_sync(*configured)

    assert [file.modified for file in changed_files(changes)] == [False]
    assert {path.read_bytes() for path in workdir.rglob('*.pdf')} == {PDF, b'%PDF of the second post'}


PLACEHOLDER = {'timecreated': None, 'message': 'It was removed', 'isdeleted': True, 'author': {'fullname': None}}


def test_placeholder_of_a_deleted_post_neither_arrives_nor_replaces_the_text(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    set_replies(forum, reply(7))
    make_old_archive(fake_moodle, configured)
    before = {path: path.read_text('utf-8') for path in workdir.rglob('*[[]7[]]*.md')}
    set_replies(forum, reply(7, **PLACEHOLDER), reply(8, **PLACEHOLDER))

    changes, _ = full_sync(*configured)

    assert names_of(changes) == ['1.pdf', '1.png']
    assert {path: path.read_text('utf-8') for path in before} == before


@pytest.mark.parametrize('field', ['author', 'attachments', 'urls', 'parentid', 'message'])
def test_post_with_a_null_field_does_not_cost_its_discussion(workdir, fake_moodle, configured, field):
    forum = Forum(fake_moodle, 1)
    set_replies(forum, reply(7))
    make_old_archive(fake_moodle, configured)
    set_replies(forum, reply(7, **{field: None}))

    full_sync(*configured)

    assert {'1.pdf', '1.png'} <= set(names(workdir))


DAMAGED_ANSWERS = [
    moodle_error('invaliduser', 'Invalid user'),
    Response('PHP Fatal error', status=500),
    [],
    {'posts': None},
    {'posts': [None]},
    {'posts': [reply(None)]},
    {'posts': [reply(1, urls={'view': ['x']})]},
    {'posts': [reply(1, attachments=5)]},
    {'posts': [reply(1, attachments=[{'filename': 'a.pdf'}])]},
    {'posts': [reply(1, attachments=[{'url': 'x'}])]},
    {'posts': [reply(1, attachments=[{'filename': 5, 'url': 'x'}])]},
    {'posts': [reply(1, attachments=[{'filename': 'a.pdf', 'url': 'x', 'filesize': 'x'}])]},
]


@pytest.mark.parametrize('damage', DAMAGED_ANSWERS)
def test_broken_discussion_costs_only_itself(workdir, fake_moodle, configured, caplog, damage):
    forum = Forum(fake_moodle, 3)
    make_old_archive(fake_moodle, configured)
    answer = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: damage if form['discussionid'] == '2' else answer(form)

    _, failed = full_sync(*configured)
    first = names(workdir)
    fake_moodle.ws[READING] = answer
    full_sync(*configured)

    assert failed == []
    assert first == [name for name in complete(forum) if name not in ('2.pdf', '2.png')]
    assert "'Task 2' in the forum 'Questions' is skipped" in caplog.text
    assert names(workdir) == complete(forum)


def test_discussion_that_fails_once_is_not_skipped(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    answer = fake_moodle.ws[READING]
    failures = [moodle_error('dmlreadexception', 'Error reading from database')]
    fake_moodle.ws[READING] = lambda form: failures.pop() if failures else answer(form)

    full_sync(*configured)

    assert names(workdir) == complete(forum)


def test_moodle_in_trouble_ends_the_run_and_loses_no_new_post(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured, missing=[])
    for number in (2, 3):
        forum.subjects[number] = f'Task {number}'
        forum.modified[number] = CREATED + number
        fake_moodle.add_file(forum.attachment(number), PDF)
        fake_moodle.add_file(forum.picture(number), b'picture')
    listing, reading = fake_moodle.ws[LISTING], fake_moodle.ws[READING]
    broken = moodle_error('sitemaintenance', 'Maintenance')

    def read_until_maintenance(form):
        if form['discussionid'] == '2':
            fake_moodle.ws[LISTING] = broken
            return broken
        return reading(form)

    fake_moodle.ws[READING] = read_until_maintenance
    with pytest.raises(Exception, match='sitemaintenance'):
        full_sync(*configured)
    fake_moodle.ws.update({LISTING: listing, READING: reading})

    sync(*configured)

    assert names(workdir) == complete(forum)


def test_page_with_only_hidden_discussions_is_not_the_end(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    answer = fake_moodle.ws[LISTING]
    hidden = {'discussions': [], 'warnings': [{'item': 'post', 'itemid': 9, 'warningcode': '1', 'message': 'x'}]}
    fake_moodle.ws[LISTING] = lambda form: (
        hidden if form['page'] == '0' else answer({**form, 'page': str(int(form['page']) - 1)})
    )

    full_sync(*configured)

    assert names(workdir) == complete(forum)


def test_listing_ends_although_moodle_repeats_the_same_page(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    answer = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: {
        **answer({**form, 'page': '0'}),
        'warnings': [{'item': 'post', 'itemid': 9, 'warningcode': '1', 'message': 'x'}],
    }

    full_sync(*configured)

    assert names(workdir) == complete(forum)


def test_all_pages_are_read_also_below_a_pinned_old_discussion(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured, missing=[])
    for number in range(2, 6):
        forum.subjects[number] = f'Task {number}'
        # The oldest comes first in the list, like a pinned one.
        forum.modified[number] = CREATED - number
        fake_moodle.add_file(forum.attachment(number), PDF)
        fake_moodle.add_file(forum.picture(number), b'picture')
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: list_discussions({**form, 'perpage': '2'})

    full_sync(*configured)

    assert names(workdir) == complete(forum)


def test_list_that_breaks_off_ends_the_run(fake_moodle, configured):
    Forum(fake_moodle, 3)
    make_old_archive(fake_moodle, configured)
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: {} if form['page'] == '1' else list_discussions({**form, 'perpage': '2'})

    with pytest.raises(Exception, match='no list of discussions'):
        full_sync(*configured)


@pytest.mark.parametrize(
    'kill_at',
    ['StateRecorder.changes_of_new_version = kill', 'StateRecorder.store_pending_files = kill', 'Task.run = kill'],
)
def test_killed_run_leaves_nothing_behind_that_a_new_one_does_not_finish(workdir, fake_moodle, configured, kill_at):
    forum = Forum(fake_moodle, 4)
    make_old_archive(fake_moodle, configured)

    killed = run_cli('--path', str(workdir), '--full-sync', prepare=KILL + kill_at)
    _, failed = full_sync(*configured)
    changes, _ = full_sync(*configured)

    assert killed.returncode not in (0, 1)
    assert failed == []
    assert changes == []
    assert names(workdir) == complete(forum)


def test_preview_changes_nothing(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    config, opts = configured
    database = StateRecorder(config, opts)

    preview = asyncio.run(
        MoodleService(config, replace(opts, full_sync=True)).fetch_state(database, keep_always_skipped=True)
    )

    assert names_of(preview) == ['1.pdf', '1.png', '2.pdf', '2.png']
    assert sync(*configured)[0] == []
    full_sync(*configured)
    assert names(workdir) == complete(forum)


def test_full_sync_without_downloads_marks_the_files_as_known(workdir, fake_moodle, configured):
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    config, opts = configured
    opts = replace(opts, full_sync=True, without_downloading_files=True)
    database = StateRecorder(config, opts)
    changes = asyncio.run(MoodleService(config, opts).fetch_state(database))
    FakeDownloadService(changes, config, opts, database).run()

    changes, _ = full_sync(*configured)

    assert changes == []
    assert names(workdir) == ['[1] Unknown.md', '[2] Unknown.md']


def test_forum_that_is_switched_off_is_not_read(workdir, fake_moodle, configured, caplog):
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    caplog.set_level('INFO')

    full_sync(*load_configured(workdir, fake_moodle, download_forums=False))

    assert fake_moodle.calls_of(LISTING) == []
    assert 'nothing is read again' in caplog.text


def test_run_says_what_it_reads_and_what_it_leaves_out(workdir, fake_moodle):
    load_configured(workdir, fake_moodle, download_forums=True, download_calendars=True)
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])

    result = run_cli('--path', str(workdir), '--full-sync')

    assert result.returncode == 0
    assert 'all forums and calendars are read again' in result.stdout + result.stderr
    assert 'submissions and lessons are still read only after a change' in result.stdout + result.stderr


class Calendar:
    def __init__(self, site):
        self.events = []
        site.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])
        site.ws['core_calendar_get_calendar_events'] = lambda form: {
            'events': [event for event in self.events if event['timestart'] >= int(form['options[timestart]'])]
        }

    def add(self, name, start=CREATED, changed=1, description=''):
        self.events.append(
            {'name': name, 'courseid': 101, 'timestart': start, 'timemodified': changed, 'description': description}
        )


@pytest.fixture
def calendar(fake_moodle):
    return Calendar(fake_moodle)


@pytest.fixture
def with_calendar(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_calendars=True)


def texts_of_events(workdir):
    return sorted(path.read_text('utf-8') for path in workdir.rglob('*.html'))


def test_event_that_an_older_version_missed_arrives(workdir, calendar, with_calendar):
    calendar.add('Later', start=CREATED + 100, changed=CREATED + 50)
    sync(*with_calendar)
    calendar.add('Missed', start=CREATED)
    unnoticed, _ = sync(*with_calendar)

    found, _ = full_sync(*with_calendar)
    again, _ = full_sync(*with_calendar)

    assert unnoticed == []
    assert [file.content_filename[17:] for file in changed_files(found)] == ['Missed']
    assert again == []


def test_events_with_the_same_time_and_name_stay_apart(workdir, calendar, with_calendar):
    calendar.add('Exam', description='group A')
    calendar.add('Exam', description='the other group')
    sync(*with_calendar)
    changes, _ = full_sync(*with_calendar)
    calendar.add('Exam', description='a third one')

    found, _ = full_sync(*with_calendar)
    again, _ = full_sync(*with_calendar)

    assert changes == again == []
    assert [file.modified for file in changed_files(found)] == [False]
    assert len(texts_of_events(workdir)) == 3


def test_missing_event_of_a_preview_is_noted_only_once(workdir, calendar, with_calendar):
    calendar.add('Later', start=CREATED + 100, changed=CREATED + 50)
    calendar.add('Exam', description='group A')
    sync(*with_calendar)
    calendar.add('Exam', description='group B')
    config, opts = with_calendar
    opts = replace(opts, full_sync=True)
    for _ in range(2):
        asyncio.run(MoodleService(config, opts).fetch_state(StateRecorder(config, opts)))

    sync(*with_calendar)

    texts = texts_of_events(workdir)
    assert len(texts) == 3
    assert ['group B' in text for text in texts].count(True) == 1
    assert StateRecorder(*with_calendar).get_pending_files() == []


def test_edited_event_keeps_its_old_version(workdir, calendar, with_calendar):
    calendar.add('Exam', description='room 1')
    sync(*with_calendar)
    calendar.events.clear()
    calendar.add('Exam', description='room 20', changed=9)

    changes, _ = full_sync(*with_calendar)

    assert [file.modified for file in changed_files(changes)] == [True]
    assert ['room 1<' in text for text in texts_of_events(workdir)].count(True) == 1
    assert len(texts_of_events(workdir)) == 2


def test_deleted_event_file_does_not_come_back(workdir, calendar, with_calendar):
    calendar.add('Exam')
    sync(*with_calendar)
    for path in workdir.rglob('*.html'):
        path.unlink()

    changes, _ = full_sync(*with_calendar)

    assert changes == []


@pytest.fixture
def old_moodle(fake_moodle):
    "Answers like mod/forum/externallib.php of Moodle 3.6, which has no addresses of posts"
    fake_moodle.site_version = '2018120300'
    forum = Forum(fake_moodle, 2)
    list_discussions = fake_moodle.ws.pop(LISTING)
    del fake_moodle.ws[READING]
    fake_moodle.ws['mod_forum_get_forum_discussions_paginated'] = list_discussions

    def describe(path, name, size):
        url = f'{fake_moodle.base_url}webservice/pluginfile.php/{path}'
        return {'filename': name, 'filepath': '/', 'filesize': size, 'fileurl': url, 'timemodified': 1}

    def read(form):
        number = int(form['discussionid'])
        shared_picture = f'33/mod_forum/attachment/{number}/attachment.png'
        post = {
            'id': number,
            'parent': 0,
            'userfullname': None,
            'modified': CREATED + number,
            'message': forum._post(number)['message'],
            'messageinlinefiles': [
                describe(forum.picture(number), f'{number}.png', 7),
                describe(shared_picture.replace('/attachment/', '/post/'), 'attachment.png', 7),
            ],
            'attachments': [
                describe(forum.attachment(number), f'{number}.pdf', len(PDF)),
                describe(shared_picture, 'attachment.png', 7),
            ],
        }
        if number == 2:
            del post['attachments'], post['messageinlinefiles']
        return json.loads(json.dumps({'posts': [post]}))

    fake_moodle.ws['mod_forum_get_forum_discussion_posts'] = read
    fake_moodle.add_file('33/mod_forum/attachment/1/attachment.png', b'picture')
    return fake_moodle


FILES_ON_OLD_MOODLE = ['1.pdf', '1.png', '2.png', '[1] Unknown.md', '[2] Unknown.md', 'attachment.png']


def test_moodle_before_3_7_gives_texts_attachments_and_pictures(workdir, old_moodle, configured):
    _, failed = sync(*configured)
    changes, _ = full_sync(*configured)

    assert failed == []
    assert changes == []
    assert names(workdir) == FILES_ON_OLD_MOODLE


def test_old_archive_of_a_moodle_before_3_7_gets_its_files(workdir, old_moodle, configured):
    make_old_archive(old_moodle, configured)
    function = 'mod_forum_get_forum_discussion_posts'
    read = old_moodle.ws[function]
    deleted = {'id': 7, 'parent': 1, 'userfullname': None, 'modified': CREATED, 'message': 'removed', 'deleted': True}
    old_moodle.ws[function] = lambda form: {'posts': [*read(form)['posts'], deleted]}

    _, failed = full_sync(*configured)
    changes, _ = full_sync(*configured)

    assert failed == []
    assert changes == []
    assert names(workdir) == FILES_ON_OLD_MOODLE
