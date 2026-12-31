"""A normal sync finds every new post once, whatever the order of the list, and asks for no more than it has to."""

import asyncio
import sqlite3
import time
from dataclasses import replace

import pytest

from moodle_dl.answer_store import AnswerStore
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.moodle.saved_posts import SavedPosts
from moodle_dl.types import File
from tests.conftest import changed_files, load_configured, sync
from tests.fake_forum import CREATED, Forum, names
from tests.fake_moodle import moodle_error

LISTING = 'mod_forum_get_forum_discussions'
READING = 'mod_forum_get_discussion_posts'
DAY = 24 * 60 * 60


@pytest.fixture
def configured(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_forums=True)


@pytest.fixture
def wait(monkeypatch):
    "Let the given number of seconds pass"
    system_time = time.time
    offset = 0

    def pass_time(seconds):
        nonlocal offset
        offset += seconds

    monkeypatch.setattr(time, 'time', lambda: system_time() + offset)
    return pass_time


def full_sync(config, opts):
    return sync(config, replace(opts, full_sync=True))


def ids_of_posts(changes):
    texts = [file for file in changed_files(changes) if file.content_type == 'description']
    return sorted(int(file.content_filename[1:].split(']')[0]) for file in texts)


def sync_ids(configured, run=sync):
    changes, _ = run(*configured)
    return ids_of_posts(changes)


def preview_ids(configured):
    return ids_of_posts(asyncio.run(MoodleService(*configured).fetch_state(StateRecorder(*configured))))


def count_requests(site, configured):
    "@return: The number of pages of the list, and of discussions, that a sync without news asks for"
    site.calls.clear()
    assert sync_ids(configured) == []
    return len(site.calls_of(LISTING)), len(site.calls_of(READING))


def execute(configured, statement):
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        connection.execute(statement)
    connection.close()


def hide(site, number):
    "@return: The function that shows the discussion in the list again"
    list_discussions = site.ws[LISTING]
    site.ws[LISTING] = lambda form: {
        'discussions': [item for item in list_discussions(form)['discussions'] if item['discussion'] != number]
    }

    def show():
        site.ws[LISTING] = list_discussions

    return show


def edit(site, number, edited):
    list_discussions, read = site.ws[LISTING], site.ws[READING]
    site.ws[LISTING] = lambda form: {
        'discussions': [
            {**item, 'modified': edited} if item['discussion'] == number else item
            for item in list_discussions(form)['discussions']
        ]
    }
    site.ws[READING] = lambda form: {
        'posts': [
            {**post, 'message': post['message'] + ' edited'} if post['id'] == number else post
            for post in read(form)['posts']
        ]
    }


def fail(site, number):
    "@return: The function that lets Moodle send the discussion again"
    read = site.ws[READING]
    site.ws[READING] = lambda form: moodle_error('x', 'x') if form['discussionid'] == str(number) else read(form)

    def repair():
        site.ws[READING] = read

    return repair


@pytest.mark.parametrize(('pinned', 'starred'), [({1}, set()), (set(), {1}), ({1}, {2}), ({1}, {1})])
def test_new_posts_below_an_old_discussion_that_is_kept_on_top_arrive(fake_moodle, configured, pinned, starred):
    forum = Forum(fake_moodle, 3)
    forum.pinned, forum.starred = pinned, starred
    sync(*configured)
    forum.add_discussion(4, CREATED + 100)
    forum.add_reply(3, 50, CREATED + 200)

    assert sync_ids(configured) == [4, 50]
    assert sync_ids(configured) == []


def test_page_that_is_full_of_pinned_discussions_is_not_the_end(fake_moodle, configured):
    forum = Forum(fake_moodle, 12)
    forum.pinned = set(range(1, 11))
    sync(*configured)
    forum.add_discussion(13, CREATED + 100)

    assert sync_ids(configured) == [13]


@pytest.mark.parametrize('run', [sync, full_sync])
def test_discussion_that_an_older_version_missed_arrives(fake_moodle, configured, run):
    forum = Forum(fake_moodle, 3)
    forum.pinned = {1}
    show = hide(fake_moodle, 2)
    # A later post moves the time of the last saved one past the discussion that is missing.
    forum.add_reply(1, 50, CREATED + 200)
    sync(*configured)
    execute(configured, 'DROP TABLE remembered_answers;')
    show()

    assert sync_ids(configured, run) == [2]
    assert sync_ids(configured, run) == []


def test_missed_discussion_far_down_in_the_list_needs_a_full_sync(fake_moodle, configured):
    Forum(fake_moodle, 15)
    show = hide(fake_moodle, 2)
    sync(*configured)
    show()

    assert sync_ids(configured) == []
    assert sync_ids(configured, full_sync) == [2]


def scenario_nothing_special(_forum):
    return 1, 0


def scenario_only_pinned_ones(forum):
    forum.pinned = {1, 2, 3}
    return 1, 0


def scenario_kept_on_top(forum):
    forum.pinned, forum.starred = {1}, {2}
    return 1, 0


def scenario_many_discussions(forum):
    for number in range(4, 40):
        forum.add_discussion(number, CREATED + number)
    forum.pinned = {1}
    return 1, 0


def scenario_older_private_reply(forum):
    forum.add_reply(2, 0, CREATED + 100, is_private=True)
    forum.add_reply(3, 50, CREATED + 200)
    return 1, 0


def scenario_private_reply_below_a_pinned_one(forum):
    forum.pinned = {1}
    forum.add_reply(2, 0, CREATED + 100, is_private=True)
    return 1, 1


def scenario_latest_post_is_a_private_reply(forum):
    # It is newer than the last saved post, so an edit or an answer that became visible can be behind it. It is read
    # again until a newer post is saved.
    forum.add_reply(3, 0, CREATED + 100, is_private=True)
    return 1, 1


def scenario_started_later(forum):
    forum.add_discussion(4, CREATED + 100, start=CREATED + 200)
    forum.add_reply(1, 50, CREATED + 300)
    return 1, 0


def scenario_scheduled(forum):
    forum.is_teacher = True
    forum.add_discussion(4, CREATED + 100, start=int(time.time()) + DAY)
    return 1, 0


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize(
    'set_up',
    [
        scenario_nothing_special,
        scenario_only_pinned_ones,
        scenario_kept_on_top,
        scenario_many_discussions,
        scenario_older_private_reply,
        scenario_private_reply_below_a_pinned_one,
        scenario_latest_post_is_a_private_reply,
        scenario_started_later,
        scenario_scheduled,
    ],
)
def test_sync_without_news_asks_for_no_more_than_the_first_page(fake_moodle, configured, set_up, run):
    expected = set_up(Forum(fake_moodle, 3))
    run(*configured)

    assert count_requests(fake_moodle, configured) == expected


def test_old_archive_without_a_note_reads_a_doubtful_discussion_once(fake_moodle, configured):
    forum = Forum(fake_moodle, 3)
    forum.add_reply(2, 0, CREATED + 100, is_private=True)
    forum.add_reply(3, 50, CREATED + 200)
    sync(*configured)
    execute(configured, 'DROP TABLE remembered_answers;')
    # Its saved posts have another name on Moodle by now.
    forum.subjects[2] = 'Renamed'

    assert count_requests(fake_moodle, configured) == (1, 1)
    assert count_requests(fake_moodle, configured) == (1, 0)


def test_posts_without_a_stored_address_count_as_saved(fake_moodle, configured):
    "Older versions did not store it."
    forum = Forum(fake_moodle, 3)
    sync(*configured)
    execute(configured, 'DROP TABLE remembered_answers;')
    execute(configured, "UPDATE files SET content_fileurl = '' WHERE content_type = 'description';")

    assert count_requests(fake_moodle, configured) == (1, 0)

    forum.add_reply(1, 50, CREATED + 100)
    assert sync_ids(configured) == [50]


def test_teacher_gets_new_posts_although_a_scheduled_discussion_is_saved(fake_moodle, configured, wait):
    forum = Forum(fake_moodle, 3)
    forum.is_teacher = True
    now = int(time.time())
    forum.add_discussion(4, now, start=now + 7 * DAY)
    first = sync_ids(configured)
    wait(DAY)
    forum.add_reply(2, 50, now + DAY)
    forum.add_reply(4, 51, now + DAY)
    second = sync_ids(configured)
    wait(DAY)
    forum.add_reply(1, 52, now + 2 * DAY)
    # The discussion starts before the next sync.
    wait(7 * DAY)
    third = sync_ids(configured)

    assert first == [1, 2, 3, 4]
    assert second == [50, 51]
    assert third == [52]


def test_many_scheduled_discussions_do_not_hide_new_ones(fake_moodle, configured, wait):
    forum = Forum(fake_moodle, 1)
    forum.is_teacher = True
    now = int(time.time())
    for number in range(2, 13):
        forum.add_discussion(number, now, start=now + number * DAY)
    sync(*configured)
    forum.add_discussion(13, now + 100)
    # All have started when the next sync runs.
    wait(30 * DAY)

    assert sync_ids(configured) == [13]


def test_student_gets_a_scheduled_discussion_although_newer_posts_are_saved(fake_moodle, configured, wait):
    forum = Forum(fake_moodle, 2)
    now = int(time.time())
    forum.add_discussion(3, now, start=now + 2 * DAY)
    forum.add_reply(1, 50, now + 100)
    wait(DAY)
    first = sync_ids(configured)
    wait(2 * DAY)

    assert first == [1, 2, 50]
    assert sync_ids(configured) == [3]


def test_post_that_is_written_while_the_sync_reads_arrives_once(fake_moodle, configured):
    configured[1].max_parallel_api_calls = 1
    forum = Forum(fake_moodle, 2)
    sync(*configured)
    forum.add_discussion(3, CREATED + 100)
    read = fake_moodle.ws[READING]

    def write_before_the_answer(form):
        if 51 not in [post_id for post_id, _ in forum.replies.get(3, [])]:
            forum.add_reply(1, 50, CREATED + 200)
            forum.add_reply(3, 51, CREATED + 300)
        return read(form)

    fake_moodle.ws[READING] = write_before_the_answer

    assert sync_ids(configured) == [3, 51]
    assert sync_ids(configured) == [50]
    assert sync_ids(configured) == []


def test_discussion_that_is_listed_twice_is_saved_once(fake_moodle, workdir, configured):
    forum = Forum(fake_moodle, 15)
    list_discussions = fake_moodle.ws[LISTING]

    def write_after_the_first_page(form):
        answer = list_discussions(form)
        if form['page'] == '0':
            forum.add_reply(1, 50, CREATED + 100)
        return answer

    fake_moodle.ws[LISTING] = write_after_the_first_page
    sync(*configured)
    fake_moodle.ws[LISTING] = list_discussions
    sync(*configured)

    texts = [name for name in names(workdir) if name.endswith('.md')]
    assert len(texts) == 16
    assert len(set(texts)) == 16


def test_new_posts_of_a_discussion_that_a_full_sync_skipped_arrive(fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    sync(*configured)
    forum.add_reply(2, 50, CREATED + 100)
    # Its post has the start as its time, so it is saved although an older one is missing.
    forum.add_discussion(3, CREATED + 50, start=CREATED + 200)
    repair = fail(fake_moodle, 2)
    first = sync_ids(configured, full_sync)
    repair()

    assert first == [3]
    assert sync_ids(configured) == [50]


def test_old_discussion_that_is_broken_is_skipped_and_tried_again(fake_moodle, configured, caplog):
    forum = Forum(fake_moodle, 3)
    show = hide(fake_moodle, 2)
    sync(*configured)
    show()
    repair = fail(fake_moodle, 2)
    forum.add_reply(1, 50, CREATED + 100)
    first = sync_ids(configured)
    repair()

    assert first == [50]
    assert "The discussion 'Task 2' in the forum 'Questions' is skipped" in caplog.text
    assert sync_ids(configured) == [2]


def test_broken_discussion_below_a_pinned_one_does_not_end_the_run(fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    forum.pinned = {1}
    sync(*configured)
    forum.add_discussion(3, CREATED + 100)
    forum.add_discussion(4, CREATED + 200)
    repair = fail(fake_moodle, 3)
    first = sync_ids(configured)
    repair()

    assert first == [4]
    assert sync_ids(configured) == [3]


def test_broken_newest_discussion_is_skipped_without_aborting_the_sync(fake_moodle, configured, caplog):
    Forum(fake_moodle, 3)
    read = fake_moodle.ws[READING]
    message = (
        'Coding error detected, it must be fixed by a programmer: '
        r'Exporter class is missing required related data: (mod_forum\local\exporters\post) '
        r'author => mod_forum\local\entities\author'
    )
    fake_moodle.ws[READING] = lambda form: (
        moodle_error('codingerror', message) if form['discussionid'] == '2' else read(form)
    )

    first = sync_ids(configured)

    assert first == [1, 3]
    assert "The discussion 'Task 2' in the forum 'Questions' is skipped" in caplog.text


def test_warning_about_a_broken_discussion_names_the_sync_that_tries_it_again(fake_moodle, configured, caplog):
    forum = Forum(fake_moodle, 2)
    forum.pinned = {1}
    sync(*configured)
    forum.add_discussion(3, CREATED + 100)
    fail(fake_moodle, 3)

    sync(*configured)
    of_normal_sync = caplog.text
    caplog.clear()
    full_sync(*configured)

    assert "because Moodle does not send it: " in of_normal_sync
    assert 'The next sync tries it again' in of_normal_sync
    assert 'The next full sync tries it again' in caplog.text


def test_forum_of_an_excluded_section_is_not_asked_for_until_it_is_included(workdir, fake_moodle, configured):
    forum = Forum(fake_moodle, 3)
    forum.pinned = {1}
    sync(*configured)
    options = {'101': {'excluded_sections': [11]}}
    excluded = load_configured(workdir, fake_moodle, download_forums=True, options_of_courses=options)
    forum.add_discussion(4, CREATED + 100)
    forum.add_reply(2, 50, CREATED + 200)

    assert count_requests(fake_moodle, excluded) == (0, 0)
    assert sync_ids(excluded, full_sync) == []
    assert sync_ids(configured) == [4, 50]


def test_post_that_the_user_skips_is_not_asked_for_in_each_sync(fake_moodle, configured):
    forum = Forum(fake_moodle, 3)
    sync(*configured)
    forum.add_reply(2, 50, CREATED + 100)
    forum.add_reply(3, 51, CREATED + 200)
    folder = '23-11-14 Task 2'
    configured[0].set_property('always_skip_files', [f'101::601::description::{folder}::[50] Unknown response to [2]'])
    first = sync_ids(configured)
    without_news = count_requests(fake_moodle, configured)
    configured[0].set_property('always_skip_files', [])

    assert first == [51]
    assert without_news == (1, 0)
    assert sync_ids(configured) == [50]


@pytest.mark.parametrize('run', [sync, full_sync])
def test_first_page_with_only_hidden_discussions_is_not_the_end(fake_moodle, configured, run):
    Forum(fake_moodle, 3)
    list_discussions = fake_moodle.ws[LISTING]
    hidden = [{'item': 'post', 'itemid': number, 'warningcode': '1', 'message': 'x'} for number in range(100, 110)]
    fake_moodle.ws[LISTING] = lambda form: (
        {'discussions': [], 'warnings': hidden}
        if form['page'] == '0'
        else list_discussions({**form, 'page': str(int(form['page']) - 1)})
    )

    assert sync_ids(configured, run) == [1, 2, 3]


def test_page_with_hidden_discussions_is_not_the_last_one(fake_moodle, configured):
    Forum(fake_moodle, 15)
    list_discussions = fake_moodle.ws[LISTING]

    def hide_one(form):
        items = list_discussions(form)['discussions']
        return {
            'discussions': [item for item in items if item['discussion'] != 10],
            'warnings': [{'itemid': 10}] if form['page'] == '0' else [],
        }

    fake_moodle.ws[LISTING] = hide_one

    assert sync_ids(configured) == [number for number in range(1, 16) if number != 10]


def test_list_ends_although_moodle_repeats_a_full_page(fake_moodle, configured):
    Forum(fake_moodle, 10)
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: list_discussions({**form, 'page': '0'})

    assert sync_ids(configured) == list(range(1, 11))


@pytest.mark.parametrize('warnings', [5, 'x', None, {'a': 1}, [5]])
def test_damaged_warnings_cost_no_post(fake_moodle, configured, warnings):
    Forum(fake_moodle, 2)
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: {**list_discussions(form), 'warnings': warnings}

    assert sync_ids(configured) == [1, 2]


def test_numbers_that_moodle_sends_as_text_cost_no_post(fake_moodle, configured):
    forum = Forum(fake_moodle, 2)
    list_discussions, read = fake_moodle.ws[LISTING], fake_moodle.ws[READING]
    fake_moodle.ws[LISTING] = lambda form: {
        'discussions': [
            {**item, 'discussion': str(item['discussion'])} for item in list_discussions(form)['discussions']
        ]
    }
    fake_moodle.ws[READING] = lambda form: {
        'posts': [{**post, 'timecreated': str(post['timecreated'])} for post in read(form)['posts']]
    }
    first = sync_ids(configured)
    forum.add_reply(1, 50, CREATED + 100)

    assert first == [1, 2]
    assert sync_ids(configured) == [50]
    assert count_requests(fake_moodle, configured) == (1, 0)


def test_new_posts_arrive_from_a_moodle_before_3_7(fake_moodle, configured, wait):
    forum = Forum(fake_moodle, 2)
    forum.answer_like_moodle_3_6()
    sync(*configured)
    # The addresses that older versions did not store
    execute(configured, "UPDATE files SET content_fileurl = '' WHERE content_type = 'description';")
    now = int(time.time())
    forum.pinned = {1}
    forum.add_discussion(3, now, start=now + 2 * DAY)
    forum.add_discussion(4, now + 1)
    forum.add_discussion(5, now + 2)
    function = 'mod_forum_get_forum_discussion_posts'
    read = fake_moodle.ws[function]
    fake_moodle.ws[function] = lambda form: moodle_error('x', 'x') if form['discussionid'] == '4' else read(form)
    first = sync_ids(configured)
    fake_moodle.ws[function] = read
    second = sync_ids(configured)
    wait(3 * DAY)
    third = sync_ids(configured)

    assert first == [5]
    assert second == [4]
    assert third == [3]
    assert sync_ids(configured) == []


@pytest.mark.parametrize('user', ['ada', 'ada@uni.example'])
def test_password_in_the_address_of_the_moodle_is_not_stored(workdir, fake_moodle, user):
    Forum(fake_moodle, 1).answer_like_moodle_3_6()
    domain = f'{user}:geheim123@{fake_moodle.domain}'
    changes, _ = sync(*load_configured(workdir, fake_moodle, download_forums=True, moodle_domain=domain))

    texts = [file for file in changed_files(changes) if file.content_type == 'description']
    assert [text.content_fileurl for text in texts] == [f'{fake_moodle.base_url}mod/forum/discuss.php?d=1#p1']


def test_discussion_that_started_after_the_update_arrives_in_an_archive_without_addresses(
    fake_moodle, configured, wait
):
    forum = Forum(fake_moodle, 2)
    now = int(time.time())
    forum.add_discussion(3, now, start=now + DAY)
    forum.add_reply(1, 50, now + 100)
    wait(200)
    sync(*configured)
    execute(configured, 'DROP TABLE remembered_answers;')
    execute(configured, "UPDATE files SET content_fileurl = '' WHERE content_type = 'description';")
    wait(2 * DAY)

    assert sync_ids(configured) == [3]


def test_edit_arrives_although_a_scheduled_discussion_is_saved(fake_moodle, configured, wait):
    forum = Forum(fake_moodle, 2)
    forum.is_teacher = True
    now = int(time.time())
    forum.add_discussion(3, now, start=now + 7 * DAY)
    sync(*configured)
    wait(DAY)
    edit(fake_moodle, 2, now + DAY)

    assert sync_ids(configured) == [2]


@pytest.mark.parametrize('has_address', [True, False])
def test_two_skipped_posts_of_one_discussion_arrive_once_from_a_moodle_before_3_7(fake_moodle, configured, has_address):
    forum = Forum(fake_moodle, 1)
    forum.answer_like_moodle_3_6()
    forum.add_reply(1, 50, CREATED + 100)
    forum.add_reply(1, 51, CREATED + 200)
    replies = [f'101::601::description::23-11-14 Task 1::[{post_id}] Unknown response to [1]' for post_id in (50, 51)]
    configured[0].set_property('always_skip_files', replies)
    first = sync_ids(configured)
    if not has_address:
        execute(configured, "UPDATE pending_files SET content = json_set(content, '$.content_fileurl', '');")
    configured[0].set_property('always_skip_files', [])

    assert first == [1]
    assert sync_ids(configured) == [50, 51]
    assert sync_ids(configured) == []


def test_damaged_list_of_a_forum_costs_only_this_sync_of_the_forum(fake_moodle, configured, caplog):
    Forum(fake_moodle, 2)
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = {}
    first = sync_ids(configured)
    fake_moodle.ws[LISTING] = list_discussions

    assert first == []
    assert "The forum 'Questions' is left for the next sync" in caplog.text
    assert sync_ids(configured) == [1, 2]


def test_error_of_moodle_for_the_list_ends_the_run(fake_moodle, configured):
    Forum(fake_moodle, 2)
    fake_moodle.ws[LISTING] = moodle_error('x', 'x')

    with pytest.raises(RequestRejectedError):
        sync(*configured)


def test_full_sync_beside_a_scheduled_discussion_loses_no_post_of_a_skipped_one(fake_moodle, configured, wait):
    forum = Forum(fake_moodle, 2)
    forum.is_teacher = True
    now = int(time.time())
    forum.add_discussion(3, now, start=now + 7 * DAY)
    sync(*configured)
    # Newer than the archive, and too many for the first page
    forum.add_reply(2, 50, now + 100)
    for number in range(4, 17):
        forum.add_discussion(number, now + 200 + number)
    wait(DAY)
    repair = fail(fake_moodle, 2)
    full_sync(*configured)
    repair()

    assert 50 in sync_ids(configured)


def test_preview_does_not_make_a_post_known(fake_moodle, configured):
    forum = Forum(fake_moodle, 3)
    show = hide(fake_moodle, 2)
    sync(*configured)
    show()
    forum.add_discussion(4, CREATED + 100)

    assert preview_ids(configured) == [2, 4]
    assert sync_ids(configured) == [2, 4]


@pytest.mark.parametrize('pinned', [set(), {1}])
def test_edited_post_arrives_although_a_preview_saw_it_first(fake_moodle, configured, pinned):
    forum = Forum(fake_moodle, 3)
    forum.pinned = pinned
    sync(*configured)
    edit(fake_moodle, 3, CREATED + 100)

    assert preview_ids(configured) == [3]
    assert sync_ids(configured) == [3]


@pytest.mark.parametrize(('method', 'action'), [('load', 'loaded'), ('save', 'stored')])
def test_sync_goes_on_although_the_note_can_not_be_used(fake_moodle, configured, monkeypatch, caplog, method, action):
    forum = Forum(fake_moodle, 2)
    sync(*configured)
    forum.add_reply(1, 50, CREATED + 100)

    def refuse(*_args):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(AnswerStore, method, refuse)

    assert sync_ids(configured) == [50]
    assert f'What is known about activity 601 can not be {action}: database is locked' in caplog.text


def test_moodle_is_not_asked_for_changes_of_an_activity_with_only_a_note(fake_moodle, configured):
    Forum(fake_moodle, 2)
    sync(*configured)
    store = AnswerStore(
        StateRecorder(*configured).db_file, configured[0].get_moodle_URL().url_base, fake_moodle.user_id
    )

    assert store.load(601, 'known_discussions') is not None
    assert store.load_times() == {}


@pytest.mark.parametrize(
    'note', ['x', '[]', '{"1": 5}', '{"x": [1, [1]]}', '{"2": [null, [1]]}', '{"2": [1, 5]}', '{"2": [Infinity, [1]]}']
)
def test_damaged_note_about_the_discussions_costs_no_post(fake_moodle, configured, note):
    forum = Forum(fake_moodle, 2)
    sync(*configured)
    execute(configured, f"UPDATE remembered_answers SET answer = '{note}' WHERE module_id = 601;")
    forum.add_reply(1, 50, CREATED + 100)

    assert sync_ids(configured) == [50]


def make_text(post_id, written, address='', module_id=601, saved=0):
    return File(
        module_id=module_id,
        section_name='Week 1',
        section_id=11,
        module_name='Questions',
        content_filepath='/',
        content_filename=f'[{post_id}] Ada',
        content_fileurl=address,
        content_filesize=0,
        content_timemodified=written,
        module_modname='forum',
        content_type='description',
        content_isexternalfile=False,
        time_stamp=saved,
    )


def test_discussion_that_moved_to_another_forum_stays_known():
    posts = SavedPosts([make_text(7, 100, 'https://moodle.invalid/mod/forum/discuss.php?d=3#p7')])

    assert posts.get_known_time_of_discussion(602, 3, 3) == 100
    assert posts.has_all([7])
    assert posts.get_time_of_last_reading(602, 3) == 0


@pytest.mark.parametrize('address', ['', None, 'https://[', 'https://moodle.invalid/mod/forum/discuss.php?d=x'])
def test_post_of_an_unknown_discussion_counts_for_all_of_its_forum(address):
    posts = SavedPosts([make_text(7, 100, address)])

    assert posts.get_known_time_of_discussion(601, 2, 3) == 100
    assert posts.get_known_time_of_discussion(602, 3, 3) == 0


def test_post_with_a_time_in_the_future_is_known_only_until_it_was_saved():
    posts = SavedPosts([make_text(7, 900, 'https://moodle.invalid/mod/forum/discuss.php?d=3#p7', saved=100)])

    assert posts.get_known_time_of_discussion(601, 2, 3) == 100
    assert posts.get_time_of_last_reading(601, 2) == 100
