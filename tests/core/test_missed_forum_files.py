"""Files of old forum posts that an older version did not save arrive once in an existing archive."""

import asyncio
import json
import sqlite3
import time
from pathlib import Path

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.discussion_queue import DiscussionQueue
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.moodle.missed_forum_files import MissedForumFiles
from moodle_dl.moodle.moodle_service import MoodleService
from tests.conftest import changed_files, load_configured, run_cli, store_link, sync
from tests.fake_forum import CREATED, KILL, PDF, Forum, complete, names
from tests.fake_moodle import moodle_error, resource_module, section, unreadable_file_error

LISTING = 'mod_forum_get_forum_discussions'
READING = 'mod_forum_get_discussion_posts'


@pytest.fixture
def configured(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_forums=True)


def execute(configured, *statements):
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        for statement in statements:
            connection.execute(statement)
    connection.close()


def make_old_archive(site, configured, missing=('%.pdf', '%.png')):
    "Sync, and leave behind what an older version would have: no notes, and no trace of the missing files."
    sync(*configured)
    for entry in changed_files(StateRecorder(*configured).get_stored_files()):
        if any(entry.content_filename.endswith(pattern.strip('%')) for pattern in missing):
            Path(entry.saved_to).unlink()
    execute(
        configured,
        *[f"DELETE FROM files WHERE content_filename LIKE '{pattern}'" for pattern in missing],
        'UPDATE files SET notified = 1',
        'DROP TABLE pending_files',
        'DROP TABLE listed_forums',
        'DROP TABLE discussion_queue',
    )
    site.calls.clear()
    site.requests.clear()


def count_calls(site):
    return len(site.calls_of(LISTING)), len(site.calls_of(READING))


def let_days_pass(monkeypatch, days):
    now = time.time()
    monkeypatch.setattr(time, 'time', lambda: now + days * 24 * 60 * 60)


def reply(number, **fields):
    post = {
        'id': number,
        'parentid': 1,
        'urls': {},
        'message': f'reply {number}',
        'timecreated': CREATED,
        'attachments': [],
    }
    return {**post, **fields}


def set_replies(forum, *replies):
    forum._posts = lambda number: [forum._post(number), *replies]


def reported_names(configured):
    return sorted(file.content_filename for file in changed_files(StateRecorder(*configured).changes_to_notify()))


def fetch(configured):
    database = StateRecorder(*configured)
    return asyncio.run(MoodleService(*configured).fetch_state(database)), database


def test_attachment_and_picture_of_old_posts_arrive_once(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 3)
    make_old_archive(fake_moodle, configured)

    _, failed = sync(*configured)
    arrived = names(workdir)
    fake_moodle.calls.clear()
    changes, _ = sync(*configured)

    assert failed == []
    assert arrived == names(workdir) == complete(forum)
    assert changes == []
    # As in every sync without a change: the first page of the list, and no discussion.
    assert count_calls(fake_moodle) == (1, 0)
    assert fake_moodle.requests_that_log_a_view == []


def test_files_of_old_posts_are_not_reported_as_new(fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    forum.subjects[3] = 'Task 3'
    forum.modified[3] = CREATED + 3
    fake_moodle.add_file(forum.attachment(3), PDF)
    fake_moodle.add_file(forum.picture(3), b'picture')

    sync(*configured)

    reported = changed_files(StateRecorder(*configured).changes_to_notify())
    assert sorted(file.content_filename for file in reported) == ['3.pdf', '3.png', '[3] Unknown']


def test_new_archive_reads_each_discussion_only_once(fake_moodle, configured):
    Forum(fake_moodle, 3)

    sync(*configured)
    sync(*configured)

    assert len(fake_moodle.calls_of(READING)) == 3


def test_forum_that_was_empty_is_not_read_again(fake_moodle, configured):
    forum = Forum(fake_moodle, 0)
    sync(*configured)
    forum.subjects[1] = 'Task 1'
    forum.modified[1] = CREATED + 1
    sync(*configured)
    fake_moodle.calls.clear()

    sync(*configured)

    assert count_calls(fake_moodle) == (1, 0)


def test_file_that_the_student_deleted_does_not_come_back(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured, missing=['2.pdf'])
    for name in ('1.pdf', '1.png', '[[]1[]] Unknown.md'):
        (path,) = workdir.rglob(name)
        path.unlink()

    sync(*configured)

    assert names(workdir) == [name for name in complete(forum) if '1' not in name]


@pytest.mark.parametrize('state', ['deleted', 'moved', 'modified'])
def test_file_that_the_archive_had_once_does_not_come_back(workdir, fake_moodle, configured, state):
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured, missing=['2.pdf'])
    execute(configured, f"UPDATE files SET {state} = 1 WHERE content_filename = '1.pdf'")

    sync(*configured)

    assert [name for name in names(workdir) if name.endswith('.pdf')] == ['1.pdf', '2.pdf']


def test_old_text_stays_although_discussion_and_author_have_new_names(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured)
    forum.subjects[1] = 'Renamed'
    build_post = forum._post
    forum._post = lambda number: {**build_post(number), 'author': {'fullname': 'Ada'}, 'message': 'edited'}

    changes, _ = sync(*configured)

    assert [file.content_filename for file in changed_files(changes)] == ['1.pdf']
    assert names(workdir) == ['1.pdf', '[1] Unknown.md']


def test_post_that_a_killed_run_lost_arrives_with_its_links(workdir, fake_moodle):
    configured = load_configured(
        workdir, fake_moodle, download_forums=True, download_links_in_descriptions=True, write_link=True
    )
    forum = Forum(fake_moodle, 3)
    build_post = forum._post
    forum._post = lambda number: {
        **build_post(number),
        'message': f'<a href="https://example.invalid/{number}">Slides</a>',
    }
    make_old_archive(fake_moodle, configured, missing=['[1] Unknown', '1.pdf', 'invalid/1', 'invalid/2'])

    changes, _ = sync(*configured)

    # The student has the text of the second post, and with it the link.
    assert sorted(file.content_filename for file in changed_files(changes)) == [
        '1.pdf',
        '[1] Unknown',
        'https://example.invalid/1',
    ]


def test_archive_with_restricted_names_knows_its_posts(workdir, fake_moodle):
    configured = load_configured(workdir, fake_moodle, download_forums=True, restricted_filenames=True)
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)

    changes, _ = sync(*configured)

    assert sorted(file.content_filename for file in changed_files(changes)) == ['1.pdf', '1.png', '2.pdf', '2.png']


def test_shortcut_that_an_older_version_saved_for_a_picture_is_replaced_silently(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured, missing=['1.png'])
    address = f'{fake_moodle.base_url}webservice/pluginfile.php/{forum.picture(1)}'
    store_link(
        *configured, workdir, address, 'picture.desktop', b'[Desktop Entry]', 'cookie_mod-description-forum', 601
    )
    execute(configured, 'UPDATE files SET notified = 1')

    sync(*configured)
    changes, _ = sync(*configured)

    assert '1.png' in names(workdir)
    assert StateRecorder(*configured).changes_to_notify() == []
    assert changes == []


def test_picture_that_an_older_version_saved_for_its_link_is_taken_over(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured, missing=['1.png'])
    address = f'{fake_moodle.base_url}webservice/pluginfile.php/{forum.picture(1)}'
    path = store_link(
        *configured, workdir, address, 'saved.png', b'picture', 'index_mod-description-forum', module_id=601
    )

    sync(*configured)

    assert path.read_bytes() == b'picture'
    assert '1.png' not in names(workdir)
    assert StateRecorder(*configured).get_pending_files() == []


def test_two_attachments_with_the_same_name_in_one_folder_both_exist(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    forum.subjects = dict.fromkeys(forum.subjects, 'Same')
    build_post = forum._post

    def build_post_with_same_name(number):
        post = build_post(number)
        post['attachments'][0]['filename'] = 'a.pdf'
        return {**post, 'message': ''}

    forum._post = build_post_with_same_name
    fake_moodle.add_file(forum.attachment(2), b'%PDF of the second post')
    make_old_archive(fake_moodle, configured, missing=[])
    # Two files of one path were one file for older versions.
    (second,) = [
        entry
        for entry in changed_files(StateRecorder(*configured).get_stored_files())
        if 'attachment/2/' in entry.content_fileurl
    ]
    Path(second.saved_to).unlink()
    StateRecorder(*configured).batch_delete_files_from_db([second])

    sync(*configured)
    changes, _ = sync(*configured)

    assert changes == []
    contents = {path.read_bytes() for path in workdir.rglob('*.pdf')}
    assert contents == {PDF, b'%PDF of the second post'}


def test_broken_discussion_costs_only_itself_and_is_tried_again_another_day(
    workdir, fake_moodle, configured, monkeypatch
):
    forum = Forum(fake_moodle, 3)
    make_old_archive(fake_moodle, configured)
    answer = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: (
        moodle_error('invaliduser', 'Invalid user') if form['discussionid'] == '2' else answer(form)
    )

    sync(*configured)
    first = names(workdir)
    fake_moodle.ws[READING] = answer
    fake_moodle.calls.clear()
    sync(*configured)
    calls = count_calls(fake_moodle)
    let_days_pass(monkeypatch, 8)
    sync(*configured)

    assert first == [name for name in complete(forum) if name not in ('2.pdf', '2.png')]
    assert calls == (1, 0)
    assert names(workdir) == complete(forum)


@pytest.mark.parametrize('answer', [[], {'posts': None}, {'posts': [None]}, {'posts': [{'id': 1, 'attachments': 5}]}])
def test_damaged_answer_does_not_stop_the_sync(workdir, fake_moodle, configured, answer):
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    read = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: answer if form['discussionid'] == '1' else read(form)

    sync(*configured)

    assert names(workdir) == ['2.pdf', '2.png', '[1] Unknown.md', '[2] Unknown.md']


def test_moodle_in_trouble_is_not_asked_for_every_discussion(workdir, fake_moodle, configured, monkeypatch):
    monkeypatch.setattr(MissedForumFiles, 'DISCUSSIONS_PER_BATCH', 2)
    forum = Forum(fake_moodle, 6)
    make_old_archive(fake_moodle, configured)
    answer = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = moodle_error('sitemaintenance', 'Maintenance')

    sync(*configured)

    assert len(fake_moodle.calls_of(READING)) == 2

    fake_moodle.ws[READING] = answer
    let_days_pass(monkeypatch, 2)
    sync(*configured)

    assert names(workdir) == complete(forum)


@pytest.mark.parametrize('damage', [moodle_error('x', 'x'), [], {'discussions': 5}, {'discussions': [None]}])
def test_forum_that_could_not_be_listed_is_listed_by_the_next_run(workdir, fake_moodle, configured, damage):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    answer = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: damage if form['perpage'] == '100' else answer(form)

    sync(*configured)

    assert '1.pdf' not in names(workdir)

    fake_moodle.ws[LISTING] = answer
    sync(*configured)

    assert names(workdir) == complete(forum)


def test_page_with_only_hidden_discussions_is_not_the_end(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    answer = fake_moodle.ws[LISTING]
    hidden = {'discussions': [], 'warnings': [{'item': 'post', 'itemid': 9, 'warningcode': '1', 'message': 'x'}]}

    def list_after_a_hidden_page(form):
        if form['perpage'] != '100':
            return answer(form)
        return hidden if form['page'] == '0' else answer({**form, 'page': str(int(form['page']) - 1)})

    fake_moodle.ws[LISTING] = list_after_a_hidden_page

    sync(*configured)

    assert names(workdir) == complete(forum)


def test_listing_ends_although_moodle_repeats_the_same_page(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    answer = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: {
        **answer({**form, 'page': '0'}),
        'warnings': [{'item': 'post', 'itemid': 9, 'warningcode': '1', 'message': 'x'}],
    }

    sync(*configured)

    assert names(workdir) == complete(forum)


@pytest.mark.parametrize(
    'kill_at',
    [
        'DiscussionQueue.add_forum = kill',
        'StateRecorder.store_pending_files = kill',
        'DiscussionQueue.remove = kill',
        'Task.run = kill',
    ],
)
def test_killed_run_continues_where_it_was(workdir, fake_moodle, configured, kill_at):
    forum = Forum(fake_moodle, 6)
    make_old_archive(fake_moodle, configured)
    prepare = KILL + 'from moodle_dl.discussion_queue import DiscussionQueue\n' + kill_at

    killed = run_cli('--path', str(workdir), prepare=prepare)
    _, failed = sync(*configured)
    changes, _ = sync(*configured)

    assert killed.returncode not in (0, 1)
    assert failed == []
    assert changes == []
    assert names(workdir) == complete(forum)
    assert len(changed_files(StateRecorder(*configured).get_stored_files())) == len(complete(forum))


def test_run_that_is_killed_later_keeps_what_was_read(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 6)
    make_old_archive(fake_moodle, configured)
    prepare = (
        KILL + 'from moodle_dl.moodle.missed_forum_files import MissedForumFiles, DiscussionQueue\n'
        'MissedForumFiles.DISCUSSIONS_PER_BATCH = 2\n'
        'remove, batches = DiscussionQueue.remove, []\n'
        'def remove_two(*args):\n    remove(*args); batches.append(1)\n    if len(batches) == 2: kill()\n'
        'DiscussionQueue.remove = remove_two\n'
    )
    run_cli('--path', str(workdir), prepare=prepare)
    fake_moodle.calls.clear()

    sync(*configured)

    # Only the normal list, and the two discussions that were not read yet.
    assert count_calls(fake_moodle) == (1, 2)
    assert names(workdir) == complete(forum)


def test_preview_without_a_download_loses_nothing(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    fetch(configured)
    fake_moodle.calls.clear()

    sync(*configured)

    assert count_calls(fake_moodle) == (1, 0)
    assert names(workdir) == complete(forum)


def test_run_without_downloads_marks_the_files_as_known(workdir, fake_moodle, configured):
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    changes, database = fetch(configured)
    FakeDownloadService(changes, *configured, database).run()

    changes, _ = sync(*configured)

    assert changes == []
    assert names(workdir) == ['[1] Unknown.md', '[2] Unknown.md']


def test_excluded_file_arrives_when_the_option_changes(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    sync(*load_configured(workdir, fake_moodle, download_forums=True, exclude_file_extensions=['pdf']))
    without_attachments = names(workdir)

    sync(*configured)

    assert not any(name.endswith('.pdf') for name in without_attachments)
    assert names(workdir) == complete(forum)


def test_forum_waits_while_forums_are_switched_off(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)

    sync(*load_configured(workdir, fake_moodle, download_forums=False))

    assert count_calls(fake_moodle) == (0, 0)

    sync(*configured)

    assert names(workdir) == complete(forum)


def test_forum_that_left_the_course_page_keeps_its_posts(workdir, fake_moodle, configured):
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    fake_moodle.course_contents[101] = [section(11, 'Week 1', [])]

    sync(*configured)

    assert len([name for name in names(workdir) if name.endswith('.md')]) == 2


def test_post_that_is_written_during_the_sync_is_reported_by_the_next_one(fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    list_discussions = fake_moodle.ws[LISTING]

    def write_after_the_normal_list(form):
        if form['perpage'] == '100':
            forum.subjects[3] = 'Task 3'
            forum.modified[3] = CREATED + 3
        return list_discussions(form)

    fake_moodle.ws[LISTING] = write_after_the_normal_list
    sync(*configured)
    assert StateRecorder(*configured).changes_to_notify() == []

    sync(*configured)

    reported = changed_files(StateRecorder(*configured).changes_to_notify())
    assert '[3] Unknown' in [file.content_filename for file in reported]


PLACEHOLDER = {
    'timecreated': None,
    'message': 'The content was removed',
    'isdeleted': True,
    'author': {'fullname': None},
}


@pytest.mark.parametrize('was_saved', [True, False])
def test_deleted_reply_does_not_cost_the_files_of_its_discussion(workdir, fake_moodle, configured, was_saved):
    forum = Forum(fake_moodle, 1)
    if was_saved:
        set_replies(forum, reply(7))
    make_old_archive(fake_moodle, configured)
    set_replies(forum, reply(7, **PLACEHOLDER))

    sync(*configured)

    texts = ['[1] Unknown.md', *(['[7] Unknown response to [1].md'] if was_saved else [])]
    assert names(workdir) == ['1.pdf', '1.png', *texts]


@pytest.mark.parametrize('field', ['author', 'attachments', 'urls', 'parentid', 'message'])
def test_post_with_a_null_field_does_not_cost_the_files_of_its_discussion(workdir, fake_moodle, configured, field):
    forum = Forum(fake_moodle, 1)
    set_replies(forum, reply(7))
    make_old_archive(fake_moodle, configured)
    set_replies(forum, reply(7, **{field: None}))

    sync(*configured)

    assert {'1.pdf', '1.png'} <= set(names(workdir))


@pytest.mark.parametrize('error', [moodle_error('invaliduser', 'Invalid user'), None])
def test_unreadable_discussions_do_not_block_the_others(workdir, fake_moodle, configured, monkeypatch, error):
    monkeypatch.setattr(MissedForumFiles, 'DISCUSSIONS_PER_BATCH', 2)
    # Also the answer of a server that fails for this discussion only
    monkeypatch.setattr(MissedForumFiles, 'SECONDS_AFTER_TROUBLE', 0)
    Forum(fake_moodle, 5)
    make_old_archive(fake_moodle, configured)
    answer = fake_moodle.ws[READING]
    broken = error or moodle_error('sitemaintenance', 'Maintenance')
    fake_moodle.ws[READING] = lambda form: broken if int(form['discussionid']) > 1 else answer(form)

    # The newest discussion comes first. A refusal ends no run.
    for _day in range(1 if error else 3):
        sync(*configured)

    assert '1.pdf' in names(workdir)


def test_discussion_that_is_gone_is_asked_for_once_a_week(fake_moodle, configured, monkeypatch):
    Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured)
    fake_moodle.ws[READING] = moodle_error('invalidrecord', 'Gone')

    sync(*configured)
    let_days_pass(monkeypatch, 2)
    sync(*configured)
    assert len(fake_moodle.calls_of(READING)) == 1

    let_days_pass(monkeypatch, 6)
    sync(*configured)
    assert len(fake_moodle.calls_of(READING)) == 2


def test_restricted_name_of_an_author_without_latin_letters_is_recognised(workdir, fake_moodle):
    configured = load_configured(workdir, fake_moodle, download_forums=True, restricted_filenames=True)
    forum = Forum(fake_moodle, 1)
    build_post = forum._post
    forum._post = lambda number: {**build_post(number), 'author': {'fullname': '\u0418\u0432\u0430\u043d'}}
    make_old_archive(fake_moodle, configured)

    sync(*configured)

    assert sorted(path.name for path in workdir.glob('Linear_Algebra/**/1*')) == ['1.md', '1.pdf', '1.png']


@pytest.mark.parametrize('field', ['filename', 'filepath', 'filesize', 'timemodified', 'url'])
@pytest.mark.parametrize('value', [None, 5, ['x'], {'x': 1}])
def test_damaged_attachment_does_not_stop_this_sync_or_the_next(workdir, fake_moodle, field, value):
    configured = load_configured(workdir, fake_moodle, download_forums=True, max_file_size=1000)
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    build_post = forum._post

    def build_damaged_post(number):
        post = build_post(number)
        if number == 1:
            post['attachments'][0][field] = value
        return post

    forum._post = build_damaged_post

    sync(*configured)
    changes, _ = sync(*configured)

    assert changes == []
    assert {'2.pdf', '2.png'} <= set(names(workdir))
    assert '' not in [file.content_filename for file in changed_files(StateRecorder(*configured).get_stored_files())]


def test_missing_post_arrives_without_an_attachment_that_has_no_address(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured, missing=['[1] Unknown', '1.pdf'])
    build_post = forum._post
    forum._post = lambda number: {**build_post(number), 'attachments': [{'filename': 'a.pdf'}]}

    _, failed = sync(*configured)

    assert failed == []
    assert '[1] Unknown.md' in names(workdir)


@pytest.mark.parametrize('post_id', [None, 'x'])
def test_post_without_an_id_is_not_saved(workdir, fake_moodle, configured, post_id):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured)
    set_replies(forum, reply(post_id))

    sync(*configured)

    assert names(workdir) == ['[1] Unknown.md']


def test_damaged_discussions_do_not_end_the_reading(workdir, fake_moodle, configured, monkeypatch):
    monkeypatch.setattr(MissedForumFiles, 'DISCUSSIONS_PER_BATCH', 1)
    forum = Forum(fake_moodle, 3)
    make_old_archive(fake_moodle, configured)
    build_post = forum._post
    forum._post = lambda number: (
        {**build_post(number), 'attachments': [{'filename': 5}]} if number > 1 else build_post(number)
    )

    sync(*configured)

    assert '1.pdf' in names(workdir)


def test_list_that_breaks_off_is_not_taken_as_complete(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 3)
    make_old_archive(fake_moodle, configured)
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: {} if form['page'] == '1' else list_discussions({**form, 'perpage': '2'})
    sync(*configured)
    fake_moodle.ws[LISTING] = list_discussions

    sync(*configured)

    assert names(workdir) == complete(forum)


def test_old_files_of_a_discussion_with_a_new_reply_are_not_reported(fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured)
    set_replies(forum, reply(7, timecreated=CREATED + 9))
    forum.modified[1] = CREATED + 9

    sync(*configured)

    assert reported_names(configured) == ['[7] Unknown response to [1]']


def test_old_files_are_not_reported_when_a_reply_follows_a_preview(fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured)
    fetch(configured)
    set_replies(forum, reply(7, timecreated=CREATED + 9))
    forum.modified[1] = CREATED + 9

    sync(*configured)

    assert reported_names(configured) == ['[7] Unknown response to [1]']


def test_old_file_that_fails_first_is_not_reported_when_it_arrives(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured)
    fake_moodle.file_errors[forum.attachment(1)] = unreadable_file_error('1.pdf')
    _, failed = sync(*configured)
    fake_moodle.file_errors.clear()

    sync(*configured)

    assert len(failed) == 1
    assert names(workdir) == complete(forum)
    assert reported_names(configured) == []


def test_forum_with_several_pages_is_read_completely(workdir, fake_moodle, configured, monkeypatch):
    forum = Forum(fake_moodle, 5)
    make_old_archive(fake_moodle, configured)
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: list_discussions({**form, 'perpage': '2'})

    sync(*configured)

    assert names(workdir) == complete(forum)


@pytest.mark.parametrize('module_id', ['abc', None, 2**70])
def test_forum_with_a_strange_id_does_not_stop_the_sync(workdir, fake_moodle, configured, module_id):
    Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured)
    forums = fake_moodle.ws['mod_forum_get_forums_by_courses']
    forums.append({'id': 3, 'course': 101, 'cmid': module_id, 'name': 'Strange'})
    answer = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: answer(form) if form['forumid'] == '2' else {'discussions': []}

    sync(*configured)

    assert '1.pdf' in names(workdir)
    assert DiscussionQueue(StateRecorder(*configured).db_file).get_ids_of_listed_forums() == {601}


@pytest.mark.parametrize('answer', [{}, {'discussions': []}, {'discussions': [{'subject': 'No id'}]}])
def test_forum_that_seems_empty_for_a_while_is_read_later(workdir, fake_moodle, configured, answer):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: answer if form['perpage'] == '100' else list_discussions(form)
    sync(*configured)
    assert fake_moodle.calls_of(READING) == []
    fake_moodle.ws[LISTING] = list_discussions

    sync(*configured)

    assert names(workdir) == complete(forum)


def test_note_of_a_picture_that_the_course_lists_elsewhere_goes(fake_moodle, configured):
    forum = Forum(fake_moodle, 1)
    url = fake_moodle.add_file('42/mod_resource/content/1/a.png', b'picture', 'image/png')
    make_old_archive(fake_moodle, configured, missing=['1.png'])
    build_post = forum._post
    forum._post = lambda number: {**build_post(number), 'message': f'<img src="{url}">'}
    module = resource_module(501, 'A', url, 'a.png', 7, 1)
    fake_moodle.course_contents[101][0]['modules'].append(module)

    fake_moodle.file_errors['42/mod_resource/content/1/a.png'] = unreadable_file_error('a.png')
    sync(*configured)
    assert len(StateRecorder(*configured).get_pending_files()) == 1
    fake_moodle.file_errors.clear()

    sync(*configured)
    sync(*configured)

    assert StateRecorder(*configured).get_pending_files() == []


def test_archive_without_forums_gets_no_tables_for_them(workdir, fake_moodle):
    configured = load_configured(workdir, fake_moodle, download_forums=False)
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [])])

    sync(*configured)

    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    tables = {row[0] for row in connection.execute('SELECT name FROM sqlite_master')}
    connection.close()
    assert not tables & {'listed_forums', 'discussion_queue'}


@pytest.mark.parametrize('error, days', [('sitemaintenance', 1), ('dmlreadexception', 1), ('invaliduser', 7)])
def test_sync_that_starts_a_little_earlier_each_day_misses_no_day(
    workdir, fake_moodle, configured, monkeypatch, error, days
):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured)
    answer = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = moodle_error(error, 'It failed')
    sync(*configured)
    fake_moodle.ws[READING] = answer

    let_days_pass(monkeypatch, days - 0.01)
    sync(*configured)

    assert names(workdir) == complete(forum)


def test_overloaded_database_is_not_asked_for_every_discussion(fake_moodle, configured, monkeypatch):
    monkeypatch.setattr(MissedForumFiles, 'DISCUSSIONS_PER_BATCH', 2)
    Forum(fake_moodle, 6)
    make_old_archive(fake_moodle, configured)
    fake_moodle.ws[READING] = moodle_error('dmlreadexception', 'Error reading from database')

    sync(*configured)

    assert len(fake_moodle.calls_of(READING)) == 2


@pytest.mark.parametrize('name, time_of_text', [('1. Forum', 1), ('[1] Someone', 0)])
def test_other_saved_text_is_not_taken_for_the_post(workdir, fake_moodle, configured, name, time_of_text):
    "The description of a forum in 2.2, and the placeholder of a post that was hidden"
    Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured)
    execute(
        configured,
        f"UPDATE files SET content_filename = '{name}', content_timemodified = {time_of_text}"
        " WHERE content_filename = '[1] Unknown'",
    )

    changes, _ = sync(*configured)

    assert '[1] Unknown' in [file.content_filename for file in changed_files(changes)]


@pytest.mark.parametrize('address', [['x'], {'x': 1}, 2**70])
def test_damaged_address_of_a_post_gets_into_no_note(workdir, fake_moodle, configured, monkeypatch, address):
    forum = Forum(fake_moodle, 2)
    make_old_archive(fake_moodle, configured, missing=['[1] Unknown'])
    build_post = forum._post
    forum._post = lambda number: {**build_post(number), 'urls': {'view': address}}
    _, failed = sync(*configured)
    forum._post = build_post
    let_days_pass(monkeypatch, 8)

    sync(*configured)

    assert failed == []
    assert names(workdir) == complete(forum)


@pytest.mark.parametrize('damage', [{'filename': None}, {'filename': ''}, {'url': 'x'}])
def test_attachment_that_can_not_be_fetched_is_named_in_the_log(workdir, fake_moodle, configured, caplog, damage):
    forum = Forum(fake_moodle, 1)
    make_old_archive(fake_moodle, configured)
    build_post = forum._post

    def build_damaged_post(number):
        post = build_post(number)
        post['attachments'][0].update(damage)
        return post

    forum._post = build_damaged_post

    _, failed = sync(*configured)

    assert failed == []
    assert names(workdir) == ['1.png', '[1] Unknown.md']
    assert "An attachment of '[1] Unknown' has no name" in caplog.text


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
    changes, _ = sync(*configured)

    assert failed == []
    assert changes == []
    assert names(workdir) == FILES_ON_OLD_MOODLE


def test_old_archive_of_a_moodle_before_3_7_gets_its_files(workdir, old_moodle, configured):
    make_old_archive(old_moodle, configured)

    _, failed = sync(*configured)
    changes, _ = sync(*configured)

    assert failed == []
    assert changes == []
    assert names(workdir) == FILES_ON_OLD_MOODLE


def test_reply_brings_no_second_copy_of_a_picture_before_3_7(workdir, old_moodle, configured):
    make_old_archive(old_moodle, configured)
    sync(*configured)
    list_discussions = old_moodle.ws['mod_forum_get_forum_discussions_paginated']
    old_moodle.ws['mod_forum_get_forum_discussions_paginated'] = lambda form: {
        'discussions': [{**item, 'timemodified': CREATED + 99} for item in list_discussions(form)['discussions']]
    }

    sync(*configured)

    assert names(workdir) == FILES_ON_OLD_MOODLE


def test_text_of_a_deleted_post_before_3_7_is_not_saved(workdir, old_moodle, configured):
    make_old_archive(old_moodle, configured)
    function = 'mod_forum_get_forum_discussion_posts'
    read = old_moodle.ws[function]
    deleted = {'id': 7, 'parent': 1, 'userfullname': None, 'modified': CREATED, 'message': 'removed', 'deleted': True}
    old_moodle.ws[function] = lambda form: {'posts': [*read(form)['posts'], deleted]}

    sync(*configured)

    assert names(workdir) == FILES_ON_OLD_MOODLE
