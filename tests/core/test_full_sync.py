"""A full sync finds what an older version missed, and brings nothing that the archive already has."""

import asyncio
import json
import sqlite3
import time
from dataclasses import replace
from pathlib import Path

import pytest
from werkzeug import Response

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestHelper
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


def fetch(configured):
    asyncio.run(MoodleService(*configured).fetch_state(StateRecorder(*configured)))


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

    assert sorted((file.content_filename == '1.png', file.moved) for file in changed_files(changes)) == [
        (False, True),
        (False, True),
        (True, False),
    ]
    assert next_changes == []
    # Only the folder of the forum has its new name.
    assert {path for path in workdir.rglob('*') if path.suffix in ('.md', '.pdf')} == {
        Path(str(path).replace('Questions', 'FAQ')) for path in before
    }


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


def test_placeholder_of_a_deleted_post_neither_arrives_nor_replaces_the_text(workdir, fake_moodle, configured, caplog):
    caplog.set_level('DEBUG')
    forum = Forum(fake_moodle, 1)
    set_replies(forum, reply(7))
    make_old_archive(fake_moodle, configured)
    before = {path: path.read_text('utf-8') for path in workdir.rglob('*[[]7[]]*.md')}
    set_replies(forum, reply(7, **PLACEHOLDER), reply(8, **PLACEHOLDER))

    changes, _ = full_sync(*configured)

    assert names_of(changes) == ['1.pdf', '1.png']
    assert {path: path.read_text('utf-8') for path in before} == before
    assert 'Left out' not in caplog.text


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
    *[{'posts': [reply(1, message=value)]} for value in (5, {'x': 1}, ['x'])],
    *[{'posts': [reply(1, timecreated=value)]} for value in ('x', ['x'], float('nan'), float('inf'), 2**70)],
    {'posts': [reply(1, attachments=5)]},
    {'posts': [reply(1, attachments=[{'filename': 'a.pdf'}])]},
    {'posts': [reply(1, attachments=[{'url': 'x'}])]},
    {'posts': [reply(1, attachments=[{'filename': 5, 'url': 'x'}])]},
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


@pytest.mark.parametrize(
    ('field', 'value'),
    [
        *[(field, value) for field in ('filesize', 'timemodified') for value in (float('nan'), 2**70)],
        ('filesize', 'x'),
    ],
)
def test_an_attachment_with_an_unusable_number_does_not_cost_its_discussion(
    workdir, fake_moodle, configured, field, value
):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    change_posts(forum, lambda _n, post: {**post, 'attachments': [{**post['attachments'][0], field: value}]})

    _, failed = full_sync(*configured)
    changes, _ = full_sync(*configured)

    assert failed == []
    assert names(workdir) == complete(forum)
    assert changes == []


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


def add_discussion(forum, number, changed):
    forum.subjects[number] = f'Task {number}'
    forum.modified[number] = CREATED + changed
    change_posts(
        forum, lambda n, post: {**post, 'timecreated': CREATED + changed} if n == number and post['id'] == n else post
    )
    forum.site.add_file(forum.attachment(number), PDF)
    forum.site.add_file(forum.picture(number), b'picture')


@pytest.mark.parametrize('has_saved_posts', [True, False])
def test_new_post_of_a_skipped_discussion_arrives_with_the_next_normal_sync(
    workdir, fake_moodle, configured, has_saved_posts
):
    forum = Forum(fake_moodle, 2)
    if has_saved_posts:
        make_old_archive(fake_moodle, configured)
    add_discussion(forum, 3, changed=30)
    add_discussion(forum, 4, changed=40)
    add_discussion(forum, 5, changed=50)
    add_discussion(forum, 6, changed=60)
    answer = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: (
        Response('Overloaded', status=500) if form['discussionid'] in ('4', '6') else answer(form)
    )

    full_sync(*configured)
    first = names(workdir)
    fake_moodle.ws[READING] = answer
    sync(*configured)
    last = names(workdir)
    changes, _ = full_sync(*configured)

    assert first == [name for name in complete(forum) if not any(number in name for number in '46')]
    assert last == complete(forum)
    assert changes == []


def test_started_discussion_arrives_although_another_one_is_skipped(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    add_discussion(forum, 3, changed=30)
    add_discussion(forum, 4, changed=40)
    list_discussions, read = fake_moodle.ws[LISTING], fake_moodle.ws[READING]
    fake_moodle.ws[LISTING] = lambda form: {
        'discussions': [
            {**item, 'timestart': CREATED + 40} if item['discussion'] == 4 else item
            for item in list_discussions(form)['discussions']
        ]
    }
    fake_moodle.ws[READING] = lambda form: moodle_error('x', 'x') if form['discussionid'] == '3' else read(form)

    full_sync(*configured)
    first = names(workdir)
    fake_moodle.ws[READING] = read
    full_sync(*configured)

    assert first == [name for name in complete(forum) if '3' not in name]
    assert names(workdir) == complete(forum)


def test_post_that_is_written_while_a_full_sync_reads_arrives_with_the_next_normal_sync(
    workdir, fake_moodle, configured, caplog
):
    caplog.set_level('DEBUG')
    configured[1].max_parallel_api_calls = 1
    forum = Forum(fake_moodle, 2)
    replies = {1: [], 2: []}
    forum._posts = lambda number: [forum._post(number), *replies[number]]
    read = fake_moodle.ws[READING]
    now = int(time.time())

    def write_after_the_first_answer(form):
        answer = read(form)
        if not replies[1]:
            # The first answer was that of discussion 2, which the list names first.
            for number, seconds in ((2, 100), (1, 200)):
                forum.modified[number] = now + seconds
                replies[number].append(reply(number + 6, timecreated=now + seconds))
        return answer

    fake_moodle.ws[READING] = write_after_the_first_answer
    full_sync(*configured)
    first = names(workdir)

    sync(*configured)

    assert first == complete(forum)
    assert "Left out 1 posts of the forum 'Questions'" in caplog.text
    assert len(names(workdir)) == len(first) + 2


@pytest.mark.parametrize('run', [sync, full_sync])
def test_discussions_that_start_later_arrive_at_once(workdir, fake_moodle, configured, run):
    "Teachers see them before. Moodle sends the start time as the time of their posts."
    forum = Forum(fake_moodle, 5)
    starts = {number: int(time.time()) + number * 7 * 24 * 60 * 60 for number in (1, 2, 4, 5)}
    change_posts(forum, lambda number, post: {**post, 'timecreated': starts.get(number, post['timecreated'])})
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: {
        'discussions': [
            {**item, 'timestart': starts.get(item['discussion'], 0)} for item in list_discussions(form)['discussions']
        ]
    }

    run(*configured)
    first = names(workdir)
    changes = [run(*configured)[0], sync(*configured)[0], full_sync(*configured)[0]]

    assert first == complete(forum)
    assert changes == [[], [], []]


@pytest.mark.parametrize('run', [sync, full_sync])
def test_everything_arrives_although_the_server_does_not_send_its_time(
    workdir, fake_moodle, configured, monkeypatch, run
):
    monkeypatch.setattr(RequestHelper, '_parse_server_time', staticmethod(lambda _header: None))
    forum = Forum(fake_moodle, 2)

    run(*configured)

    assert names(workdir) == complete(forum)


@pytest.mark.parametrize('run', [sync, full_sync])
def test_post_that_is_newer_than_its_discussion_arrives(workdir, fake_moodle, configured, run):
    "The start time of a discussion, or before Moodle 3.7 an edit"
    forum = Forum(fake_moodle, 1)
    set_replies(forum, reply(7, timecreated=int(time.time()) - 3600))

    run(*configured)

    assert len(names(workdir)) == len(complete(forum)) + 1


@pytest.mark.parametrize('run', [sync, full_sync])
def test_listed_post_arrives_although_the_clock_of_the_server_is_slow(workdir, fake_moodle, configured, run):
    forum = Forum(fake_moodle, 1)
    future = int(time.time()) + 3600
    forum.modified[1] = future
    set_replies(forum, reply(7, timecreated=future))

    run(*configured)

    assert len(names(workdir)) == len(complete(forum)) + 1


def test_skipped_discussion_with_an_impossible_time_ends_no_run(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    read = fake_moodle.ws[READING]
    forum.modified[2] = 10**15
    fake_moodle.ws[READING] = lambda form: moodle_error('x', 'x') if form['discussionid'] == '2' else read(form)

    full_sync(*configured)

    assert '1.pdf' in names(workdir)


def test_skipped_old_discussion_holds_no_new_post_back(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    add_discussion(forum, 3, changed=30)
    answer = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: moodle_error('x', 'x') if form['discussionid'] == '1' else answer(form)

    full_sync(*configured)

    assert names(workdir) == [name for name in complete(forum) if name not in ('1.pdf', '1.png')]


@pytest.mark.parametrize(
    'damage', [{'subject': 5}, {'subject': None}, {'created': 'x'}, {'timemodified': ['x']}, {'created': float('nan')}]
)
def test_damaged_entry_in_the_list_of_discussions_ends_no_run(workdir, fake_moodle, configured, damage):
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    answer = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: {'discussions': [{**item, **damage} for item in answer(form)['discussions']]}

    full_sync(*configured)

    assert sorted(path.name for path in workdir.rglob('*.p[dn][fg]')) == ['1.pdf', '1.png', '2.pdf', '2.png']


def test_discussion_without_a_usable_id_costs_only_itself(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    answer, read = fake_moodle.ws[LISTING], fake_moodle.ws[READING]
    fake_moodle.ws[LISTING] = lambda form: {
        'discussions': [*answer(form)['discussions'], *([{'discussion': 'x'}] if form['page'] == '0' else [])]
    }
    fake_moodle.ws[READING] = lambda form: moodle_error('x', 'x') if form['discussionid'] == '0' else read(form)

    full_sync(*configured)

    assert names(workdir) == complete(forum)
    assert '0' not in [call['discussionid'] for call in fake_moodle.calls_of(READING)]


def test_normal_sync_saves_no_placeholder(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    set_replies(forum, reply(7, **PLACEHOLDER))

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


def test_list_that_breaks_off_loses_no_post(workdir, fake_moodle, configured, caplog):
    forum = Forum(fake_moodle, 3)
    make_old_archive(fake_moodle, configured)
    before = names(workdir)
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: {} if form['page'] == '1' else list_discussions({**form, 'perpage': '2'})

    full_sync(*configured)
    after_the_fault = names(workdir)
    fake_moodle.ws[LISTING] = list_discussions
    full_sync(*configured)

    assert after_the_fault == before
    assert 'no list of discussions' in caplog.text
    assert names(workdir) == complete(forum)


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
    asyncio.run(FakeDownloadService(changes, config, opts, database).run())

    changes, _ = full_sync(*configured)

    assert changes == []
    assert names(workdir) == ['[1] Unknown.md', '[2] Unknown.md']


def test_forum_that_is_switched_off_is_not_read(workdir, fake_moodle, configured, caplog):
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    caplog.set_level('INFO')

    full_sync(*load_configured(workdir, fake_moodle, download_forums=False))

    assert fake_moodle.calls_of(LISTING) == []
    assert 'all introductions of quizzes are read again' in caplog.text


@pytest.mark.parametrize(
    'options, expected, unexpected',
    [
        (
            {'download_forums': True, 'download_calendars': True},
            'all calendars and forums and introductions of quizzes are read again',
            'log a view',
        ),
        (
            {'download_forums': True, 'download_lessons': True},
            'all forums and introductions of quizzes are read again',
            'submissions',
        ),
        (
            {'download_submissions': True, 'download_lessons': True},
            'submissions and lessons are still',
            'all lessons are',
        ),
    ],
)
def test_run_says_what_it_reads_and_what_it_leaves_out(workdir, fake_moodle, caplog, options, expected, unexpected):
    configured = load_configured(workdir, fake_moodle, **options)
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])
    caplog.set_level('INFO')

    full_sync(*configured)

    assert expected in caplog.text
    assert unexpected not in caplog.text


def test_forums_of_a_moodle_before_2_8_are_not_named_as_read(fake_moodle, configured, caplog):
    fake_moodle.site_version = '2014051200'
    Forum(fake_moodle, 1)
    caplog.set_level('INFO')

    full_sync(*configured)

    assert 'nothing is read again' in caplog.text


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


def copies_of(workdir, *descriptions):
    texts = texts_of_events(workdir)
    return [sum(f'{description}</div>' in text for text in texts) for description in descriptions]


@pytest.mark.parametrize('both_at_first', [True, False])
@pytest.mark.parametrize('runs', [[sync, sync, sync], [full_sync, sync, sync, full_sync], [sync, full_sync, sync]])
def test_events_with_the_same_time_and_name_stay_apart(workdir, calendar, with_calendar, both_at_first, runs):
    calendar.add('Exam', description='group A', changed=5)
    if both_at_first:
        calendar.add('Exam', description='the other group', changed=6)
    sync(*with_calendar)
    if not both_at_first:
        calendar.add('Exam', description='the other group', changed=6)

    changes = [names_of(run(*with_calendar)[0]) for run in runs]

    assert [len(names) for names in changes] == [0 if both_at_first else 1] + [0] * (len(runs) - 1)
    assert copies_of(workdir, 'group A', 'the other group') == [1, 1]
    assert len(texts_of_events(workdir)) == 2


@pytest.mark.parametrize('run', [sync, full_sync])
def test_edited_event_and_a_new_one_with_the_same_name_arrive_together(workdir, calendar, with_calendar, run):
    calendar.add('Exam', description='room 1', changed=5)
    sync(*with_calendar)
    calendar.events.clear()
    calendar.add('Exam', description='room 20', changed=6)
    calendar.add('Exam', description='another group', changed=7)

    run(*with_calendar)
    changes, _ = run(*with_calendar)

    assert changes == []
    assert copies_of(workdir, 'room 1', 'room 20', 'another group') == [1, 1, 1]


@pytest.mark.parametrize('is_other_deleted', [True, False])
@pytest.mark.parametrize('run', [sync, full_sync])
def test_edited_event_does_not_replace_another_one_with_the_same_name(
    workdir, calendar, with_calendar, run, is_other_deleted
):
    calendar.add('Exam', description='group A', changed=5)
    calendar.add('Exam', description='group B', changed=6)
    sync(*with_calendar)
    calendar.events[1].update(description='group B, room 2', timemodified=7)
    if is_other_deleted:
        del calendar.events[0]

    changes, _ = run(*with_calendar)
    again, _ = run(*with_calendar)

    # Without the other one, nothing tells which of the two saved events was edited.
    assert [file.modified for file in changed_files(changes)] == [not is_other_deleted]
    assert again == []
    assert copies_of(workdir, 'group A', 'group B', 'group B, room 2') == [1, 1, 1]
    old_versions = [path.read_text('utf-8') for path in workdir.rglob('*_old*')]
    assert ['group B</div>' in text for text in old_versions] == ([] if is_other_deleted else [True])


@pytest.mark.parametrize('has_other_event', [True, False])
@pytest.mark.parametrize('run', [sync, full_sync])
def test_event_that_is_edited_again_after_a_kill_arrives_once(workdir, calendar, with_calendar, run, has_other_event):
    calendar.add('Exam', description='version 1', changed=5)
    if has_other_event:
        calendar.add('Exam', description='the other group', changed=4)
    sync(*with_calendar)
    calendar.events[0].update(description='version 2..', timemodified=6)
    run_cli('--path', str(workdir), prepare=KILL + 'Task.run = kill')
    calendar.events[0].update(description='version 3....', timemodified=7)

    run(*with_calendar)
    changes, _ = run(*with_calendar)

    assert changes == []
    assert copies_of(workdir, 'version 1', 'version 2..', 'version 3....') == [1, 0, 1]
    assert ['version 1</div>' in path.read_text('utf-8') for path in workdir.rglob('*_old*')] == [True]
    assert StateRecorder(*with_calendar).get_pending_files() == []


def test_edited_event_beside_another_one_replaces_its_noted_version(workdir, calendar, with_calendar):
    calendar.add('Exam', description='group A', changed=5)
    sync(*with_calendar)
    calendar.add('Exam', description='version 1', changed=6)
    fetch(with_calendar)
    calendar.events[1].update(description='version 2..', timemodified=7)

    sync(*with_calendar)

    assert copies_of(workdir, 'group A', 'version 1', 'version 2..') == [1, 0, 1]


@pytest.mark.parametrize('run', [sync, full_sync])
def test_new_event_that_was_changed_when_an_edited_one_was_saved_arrives(workdir, calendar, with_calendar, run):
    calendar.add('Exam', description='group A', changed=5)
    sync(*with_calendar)
    calendar.events[0].update(timemodified=9)
    calendar.add('Exam', description='the other group', changed=5)

    run(*with_calendar)

    assert copies_of(workdir, 'the other group') == [1]


@pytest.mark.parametrize('run', [sync, full_sync])
def test_event_page_in_another_language_is_no_edited_event(calendar, with_calendar, run):
    calendar.add('Exam', description='group A', changed=5)
    calendar.add('Test', changed=5)
    sync(*with_calendar)
    # The date in the page is longer or shorter, depending on the language of the system.
    execute(with_calendar, 'UPDATE files SET content_filesize = content_filesize + 7')

    changes, _ = run(*with_calendar)

    assert changes == []


@pytest.mark.parametrize('saved_events', [1, 2])
def test_events_changed_at_the_same_time_stay_apart_in_another_language(workdir, calendar, with_calendar, saved_events):
    calendar.add('Exam', description='the other group', changed=5)
    calendar.add('Exam', description='group A', changed=5)
    missing_event = calendar.events.pop(0) if saved_events == 1 else None
    sync(*with_calendar)
    execute(with_calendar, 'UPDATE files SET content_filesize = content_filesize + 7')
    if missing_event is not None:
        calendar.events.insert(0, missing_event)

    changes, _ = full_sync(*with_calendar)
    again, _ = full_sync(*with_calendar)

    assert copies_of(workdir, 'the other group') == [1]
    assert again == []
    assert saved_events == 1 or changes == []


def test_preview_of_a_new_event_leaves_no_note(calendar, with_calendar):
    calendar.add('Exam')
    fetch(with_calendar)

    assert StateRecorder(*with_calendar).get_pending_files() == []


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
