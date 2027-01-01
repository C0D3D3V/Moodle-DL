"""A discussion that Moodle does not send costs only itself, and its posts arrive once when Moodle sends them again."""

import asyncio
import contextlib
import random
import sqlite3
import threading
import time
from dataclasses import replace

import pytest
from werkzeug import Response

from moodle_dl.answer_store import ALL_USERS, AnswerStore
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.mods import forum as forum_mod
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.remembered_answers import NO_ACTIVITY
from moodle_dl.moodle.request_helper import RequestHelper
from tests.conftest import changed_files, load_configured, run_cli, sync
from tests.fake_forum import CREATED, KILL, Forum, ids_of_posts
from tests.fake_moodle import moodle_error, section

LISTING = 'mod_forum_get_forum_discussions'
READING = 'mod_forum_get_discussion_posts'
DAY = 24 * 60 * 60
# Recorded from Moodle 4.5
CODING_ERROR = moodle_error(
    'codingerror',
    'Coding error detected, it must be fixed by a programmer: Exporter class is missing required related data:'
    r' (mod_forum\local\exporters\post) author => mod_forum\local\entities\author',
    'coding_exception',
)
GONE = {'exception': 'Error', 'message': 'Call to a member function get_forum_id() on null'}
GONE_BEFORE_3_7 = moodle_error('invalidrecord', "Can't find data record in database table forum_discussions.")
SERVER_ERROR = Response('Internal error', status=500)
DATABASE_ERROR = moodle_error('dmlreadexception', 'Error reading from database', 'dml_read_exception')
ERROR_OF_PHP = {'exception': 'Error', 'message': 'Call to a member function get() on null'}
WEB_PAGE = Response('<html>Fatal error</html>', content_type='text/html')


@pytest.fixture
def configured(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_forums=True)


@pytest.fixture(autouse=True)
def no_pause_before_second_try(monkeypatch):
    monkeypatch.setattr(forum_mod, 'SECONDS_BEFORE_SECOND_TRY', 0)


@pytest.fixture
def faults():
    "What Moodle answers instead of the posts, by the id of the discussion, see make_forum()"
    return {}


def make_forum(site, faults, posts):
    forum = Forum(site, posts)
    read = site.ws[READING]
    site.ws[READING] = lambda form: faults.get(int(form['discussionid'])) or read(form)
    return forum


def add_second_forum(site, ids_in_it):
    """
    The forum `News` with the id 3. A test can change the returned list of forums.
    @param ids_in_it: The discussions that are there and not in the first forum. A test can change them.
    """
    site.course_contents[101].append(section(12, 'Week 2', [{'id': 602, 'name': 'News', 'modname': 'forum'}]))
    forums = [
        {'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions'},
        {'id': 3, 'course': 101, 'cmid': 602, 'name': 'News'},
    ]
    site.ws['mod_forum_get_forums_by_courses'] = lambda _form: forums
    list_discussions, read = site.ws[LISTING], site.ws[READING]

    def list_one_forum(form):
        everything = list_discussions({'page': 0, 'perpage': 1000})['discussions']
        listed = [item for item in everything if (item['discussion'] in ids_in_it) == (form['forumid'] == '3')]
        first = int(form['page']) * int(form['perpage'])
        return {'discussions': listed[first : first + int(form['perpage'])]}

    def read_with_forum(form):
        answer = read(form)
        is_second = int(form['discussionid']) in ids_in_it
        return {**answer, 'forumid': 3 if is_second else 2} if 'forumid' in answer else answer

    site.ws.update({LISTING: list_one_forum, READING: read_with_forum})
    return forums


def untick_course(site, configured):
    site.add_course(102, 'History', [])
    configured[0].set_property('dont_download_course_ids', [101])
    site.ws['mod_forum_get_forums_by_courses'] = []


def tick_course_again(site, configured):
    configured[0].set_property('dont_download_course_ids', [])
    site.ws['mod_forum_get_forums_by_courses'] = [{'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions'}]


def full_sync(config, opts):
    return sync(config, replace(opts, full_sync=True))


def sync_ids(configured, run=sync):
    changes, _ = run(*configured)
    return ids_of_posts(changes)


def preview_ids(configured):
    return ids_of_posts(asyncio.run(MoodleService(*configured).fetch_state(StateRecorder(*configured))))


def count_requests(site, configured, run=sync):
    "@return: The number of pages of the list, and the discussions that were asked for"
    site.calls.clear()
    run(*configured)
    return len(site.calls_of(LISTING)), sorted(int(call['discussionid']) for call in site.calls_of(READING))


def load_note(site, configured):
    database = StateRecorder(*configured)
    store = AnswerStore(database.db_file, configured[0].get_moodle_URL().url_base, ALL_USERS)
    stored = store.load(NO_ACTIVITY, 'skipped_discussions')
    return stored.answer if stored is not None else {}


def refuse(*_args):
    raise sqlite3.OperationalError('database is locked')


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize('has_archive', [False, True])
@pytest.mark.parametrize('broken', [{5}, {4}, {3}, {3, 4, 5}])
def test_broken_discussions_cost_only_themselves(fake_moodle, configured, faults, caplog, run, has_archive, broken):
    forum = make_forum(fake_moodle, faults, 2)
    saved = sync_ids(configured) if has_archive else []
    for number in (3, 4, 5):
        forum.add_discussion(number, CREATED + number * 100)
    faults.update(dict.fromkeys(broken, CODING_ERROR))

    first = sync_ids(configured, run)
    faults.clear()
    second = sync_ids(configured)

    assert sorted(saved + first) == [number for number in range(1, 6) if number not in broken]
    for number in broken:
        assert f"The discussion 'Task {number}' in the forum 'Questions' is skipped" in caplog.text
    assert 'It is tried again in later runs' in caplog.text
    assert f'Forum discussions that could not be read completely in this run: {len(broken)}.' in caplog.text
    assert second == sorted(broken)
    assert sync_ids(configured) == []


def test_another_forum_and_another_course_arrive(fake_moodle, configured, faults):
    make_forum(fake_moodle, faults, 1)
    faults[1] = CODING_ERROR
    fake_moodle.add_course(102, 'History', [section(12, 'Week 1', [{'id': 602, 'name': 'News', 'modname': 'forum'}])])
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws['mod_forum_get_forums_by_courses'] = [
        {'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions'},
        {'id': 3, 'course': 102, 'cmid': 602, 'name': 'News'},
    ]
    other = {'discussion': 9, 'subject': 'Exam', 'timemodified': CREATED, 'created': CREATED}
    fake_moodle.ws[LISTING] = lambda form: (
        list_discussions(form) if form['forumid'] == '2' else {'discussions': [other] if form['page'] == '0' else []}
    )
    faults[9] = {'posts': [{'id': 9, 'message': 'Room 5', 'timecreated': CREATED}]}

    assert sync_ids(configured) == [9]


@pytest.mark.parametrize('newer', [0, 9, 12])
def test_repaired_discussion_arrives_below_newer_ones(fake_moodle, configured, faults, newer):
    forum = make_forum(fake_moodle, faults, 2)
    sync(*configured)
    forum.add_discussion(3, CREATED + 100)
    faults[3] = CODING_ERROR
    sync(*configured)
    numbers = list(range(4, 4 + newer))
    for number in numbers:
        forum.add_discussion(number, CREATED + 100 + number)
    newer_ones = sync_ids(configured)
    faults.clear()

    assert newer_ones == numbers
    assert sync_ids(configured) == [3]
    assert sync_ids(configured) == []


@pytest.mark.parametrize('run', [sync, full_sync])
def test_discussion_deep_in_a_first_sync_arrives_after_its_repair(fake_moodle, configured, faults, run):
    make_forum(fake_moodle, faults, 25)
    faults[4] = CODING_ERROR
    first = sync_ids(configured, run)
    faults.clear()

    assert first == [number for number in range(1, 26) if number != 4]
    assert sync_ids(configured) == [4]
    assert sync_ids(configured) == []


def test_new_reply_in_a_stored_discussion_arrives_after_its_repair(fake_moodle, configured, faults):
    forum = make_forum(fake_moodle, faults, 14)
    sync(*configured)
    forum.add_reply(2, 50, CREATED + 100)
    faults[2] = CODING_ERROR
    first = sync_ids(configured)
    for number in range(20, 32):
        forum.add_discussion(number, CREATED + 200 + number)
    second = sync_ids(configured)
    # The author has another name after the repair.
    forum.subjects[2] = 'Renamed'
    forum.add_reply(2, 51, CREATED + 300)
    faults.clear()

    assert first == []
    assert second == list(range(20, 32))
    assert sync_ids(configured) == [50, 51]
    assert sync_ids(configured) == []


@pytest.mark.parametrize('run', [sync, full_sync])
def test_saved_posts_of_a_skipped_discussion_do_not_count_as_deleted(fake_moodle, configured, faults, run):
    forum = make_forum(fake_moodle, faults, 3)
    sync(*configured)
    saved = changed_files(StateRecorder(*configured).get_stored_files())
    forum.add_reply(2, 50, CREATED + 100)
    faults[2] = CODING_ERROR

    changes, _ = run(*configured)

    assert changes == []
    assert len(changed_files(StateRecorder(*configured).get_stored_files())) == len(saved)


def test_discussion_that_breaks_again_is_noted_again(fake_moodle, configured, faults):
    forum = make_forum(fake_moodle, faults, 2)
    faults[1] = CODING_ERROR
    first = sync_ids(configured)
    faults.clear()
    second = sync_ids(configured)
    forum.add_reply(1, 50, CREATED + 100)
    faults[1] = CODING_ERROR
    third = sync_ids(configured)
    for number in range(20, 32):
        forum.add_discussion(number, CREATED + 200 + number)
    sync(*configured)
    faults.clear()

    assert (first, second, third) == ([2], [1], [])
    assert sync_ids(configured) == [50]
    assert sync_ids(configured) == []


@pytest.mark.parametrize('answer', [GONE, GONE_BEFORE_3_7])
def test_deleted_discussion_is_not_asked_for_again(fake_moodle, configured, faults, caplog, answer):
    caplog.set_level('INFO')
    forum = make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    faults[2] = answer
    while_it_is_listed = count_requests(fake_moodle, configured)
    del forum.subjects[2]
    after_it_was_deleted = count_requests(fake_moodle, configured)

    assert while_it_is_listed == after_it_was_deleted == (1, [2])
    assert "'Task 2' in the forum 'Questions' does not exist on Moodle any more" in caplog.text
    assert count_requests(fake_moodle, configured) == (1, [])


@pytest.mark.parametrize('answer', [CODING_ERROR, moodle_error('requireloginerror', 'x')])
def test_discussion_that_is_not_listed_any_more_stays_noted(fake_moodle, configured, faults, answer):
    "A teacher can move it to another forum, which the student maybe can not open yet."
    forum = make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    faults[2] = answer
    forum.add_discussion(3, CREATED + 100)
    subject = forum.subjects.pop(2)
    second = sync_ids(configured)
    faults.clear()
    forum.subjects[2] = subject

    assert second == [3]
    assert sync_ids(configured) == [2]


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize('first', [2, 3])
def test_discussion_that_moved_to_another_forum_arrives_once(fake_moodle, configured, faults, run, first):
    make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    faults.clear()
    add_second_forum(fake_moodle, {2})
    is_first_list_sent = threading.Event()
    list_discussions = fake_moodle.ws[LISTING]

    def list_in_this_order(form):
        if form['forumid'] != str(first):
            assert is_first_list_sent.wait(20)
        elif form['page'] == '0':
            is_first_list_sent.set()
        return list_discussions(form)

    fake_moodle.ws[LISTING] = list_in_this_order
    arrived = sync_ids(configured, run)

    assert arrived == [2]
    assert sync_ids(configured) == []


@pytest.mark.parametrize(
    'note',
    [
        '{"2": 5}',
        '{"2": {}}',
        '{"2": {"subject": 5, "tried_often_since": "x", "last_try": [], "posts_of_users": {"7": ["x"]}}}',
    ],
)
def test_damaged_entry_of_the_note_loses_no_post(fake_moodle, configured, faults, note):
    forum = make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    for number in range(20, 32):
        forum.add_discussion(number, CREATED + number)
    sync(*configured)
    faults.clear()
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        connection.execute("UPDATE remembered_answers SET answer = ? WHERE request = 'skipped_discussions'", (note,))
    connection.close()

    changes, _ = sync(*configured)
    assert ids_of_posts(changes) == [2]
    folders = {file.content_filepath for file in changed_files(changes) if file.content_type == 'description'}
    assert folders == {'Discussion 2'}


@pytest.mark.parametrize('is_repaired', [True, False])
def test_unreadable_note_is_reported_once(fake_moodle, configured, faults, caplog, is_repaired):
    make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        connection.execute("UPDATE remembered_answers SET answer = '{' WHERE request = 'skipped_discussions'")
    connection.close()
    if is_repaired:
        faults.clear()
    caplog.clear()
    sync(*configured)
    first_texts = caplog.text
    caplog.clear()
    sync(*configured)

    assert "The note 'skipped_discussions' of the archive is damaged" in first_texts
    assert 'is damaged' not in caplog.text


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize(('method', 'text_of_method'), [('load', 'loaded'), ('save', 'stored')])
def test_forum_is_left_for_the_next_run_if_nothing_can_be_noted(
    fake_moodle, configured, faults, monkeypatch, caplog, method, text_of_method, run
):
    make_forum(fake_moodle, faults, 14)
    faults[2] = CODING_ERROR

    with monkeypatch.context() as patch:
        patch.setattr(AnswerStore, method, refuse)
        first = sync_ids(configured, run)
    texts = caplog.text
    second = sync_ids(configured, run)
    faults.clear()

    assert first == []
    assert 'its skipped discussions can not be noted' in texts
    assert 'They are noted' not in texts
    assert f"The note 'skipped_discussions' of the archive can not be {text_of_method}" in texts
    assert second == [number for number in range(1, 15) if number != 2]
    assert sync_ids(configured) == [2]


@pytest.mark.parametrize('breaks_at', ['failure', 'success'])
def test_killed_run_loses_no_post(workdir, fake_moodle, configured, faults, breaks_at):
    forum = make_forum(fake_moodle, faults, 14)
    faults[2] = CODING_ERROR
    if breaks_at == 'success':
        sync(*configured)
        faults.clear()
        for number in range(20, 32):
            forum.add_discussion(number, CREATED + number)

    killed = run_cli('--path', str(workdir), prepare=KILL + 'StateRecorder.changes_of_new_version = kill')
    faults.clear()
    sync(*configured)
    sync(*configured)

    saved = changed_files(StateRecorder(*configured).get_stored_files())
    texts = [file for file in saved if file.content_type == 'description']
    assert killed.returncode not in (0, 1)
    assert len(texts) == len({file.content_filename for file in texts}) == len(forum.subjects)


@pytest.mark.parametrize('days_until_repair', [0, 30])
def test_preview_does_not_end_the_search(fake_moodle, configured, faults, wait, days_until_repair):
    forum = make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    preview_while_broken = preview_ids(configured)
    sync(*configured)
    for number in range(20, 32):
        forum.add_discussion(number, CREATED + number)
    sync(*configured)
    wait(days_until_repair * DAY)
    faults.clear()

    assert preview_while_broken == [1]
    assert preview_ids(configured) == [2]
    assert preview_ids(configured) == [2]
    assert sync_ids(configured) == [2]


@pytest.mark.parametrize(
    'answer',
    [
        *[
            moodle_error(code, 'x')
            for code in (
                'invalidtoken',
                'accessexception',
                'sitemaintenance',
                'upgraderunning',
                'sitepolicynotagreed',
                'forcepasswordchangenotice',
                'dbconnectionfailed',
                'ex_unabletolock',
            )
        ],
        Response('Too many', status=429),
        Response('Overloaded', status=503),
    ],
    ids=lambda answer: answer['errorcode'] if isinstance(answer, dict) else answer.status_code,
)
@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize('is_noted', [False, True])
def test_error_that_concerns_everything_ends_the_run(
    fake_moodle, configured, faults, monkeypatch, answer, run, is_noted
):
    monkeypatch.setattr(RequestHelper, 'MAX_RETRIES', 1)
    forum = make_forum(fake_moodle, faults, 2)
    if is_noted:
        faults[2] = CODING_ERROR
        sync(*configured)
    note = load_note(fake_moodle, configured)
    forum.add_discussion(3, CREATED + 100)
    faults[2 if is_noted else 3] = answer

    # The type depends on the error.
    with pytest.raises(Exception, match=r'.'):
        run(*configured)
    faults.clear()

    assert load_note(fake_moodle, configured) == note
    assert sync_ids(configured) == ([2, 3] if is_noted else [1, 2, 3])


@pytest.mark.parametrize('answer', [SERVER_ERROR, WEB_PAGE])
@pytest.mark.parametrize('broken', [1, 12])
def test_server_error_is_noted_only_if_the_list_still_answers(fake_moodle, configured, faults, answer, broken):
    make_forum(fake_moodle, faults, broken)
    faults.update(dict.fromkeys(range(1, broken + 1), answer))
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: answer if fake_moodle.calls_of(READING) else list_discussions(form)

    with pytest.raises(ConnectionError):
        sync(*configured)
    note = load_note(fake_moodle, configured)
    fake_moodle.ws[LISTING] = list_discussions
    first = sync_ids(configured)
    faults.clear()
    repaired = sync_ids(configured) + sync_ids(configured)

    assert note == {}
    assert first == []
    assert sorted(repaired) == list(range(1, broken + 1))


@pytest.mark.parametrize('answer', [DATABASE_ERROR, ERROR_OF_PHP, {'posts': None}])
@pytest.mark.parametrize('broken', [1, 12])
def test_unknown_error_is_noted_only_if_the_list_still_answers(fake_moodle, configured, faults, caplog, answer, broken):
    make_forum(fake_moodle, faults, broken)
    faults.update(dict.fromkeys(range(1, broken + 1), answer))
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: answer if fake_moodle.calls_of(READING) else list_discussions(form)

    while_all_fails = sync_ids(configured)
    note = load_note(fake_moodle, configured)
    fake_moodle.ws[LISTING] = list_discussions
    faults.clear()

    assert while_all_fails == []
    assert note == {}
    assert "The forum 'Questions' is left for the next run" in caplog.text
    assert sync_ids(configured) == list(range(1, broken + 1))


def test_list_is_checked_again_for_a_doubt_after_the_first_check(fake_moodle, configured, faults):
    make_forum(fake_moodle, faults, 11)
    faults.update(dict.fromkeys(range(2, 12), DATABASE_ERROR))
    list_discussions, read = fake_moodle.ws[LISTING], fake_moodle.ws[READING]
    is_checked = threading.Event()

    def break_after_the_check(form):
        if is_checked.is_set():
            return DATABASE_ERROR
        if fake_moodle.calls_of(READING):
            is_checked.set()
        return list_discussions(form)

    def answer_the_first_one_last(form):
        if form['discussionid'] != '1':
            return read(form)
        assert is_checked.wait(20)
        return DATABASE_ERROR

    fake_moodle.ws.update({LISTING: break_after_the_check, READING: answer_the_first_one_last})
    first = sync_ids(configured)

    assert first == []
    assert load_note(fake_moodle, configured) == {}


def test_second_try_comes_after_a_pause(fake_moodle, configured, faults, monkeypatch):
    make_forum(fake_moodle, faults, 1)
    faults[1] = DATABASE_ERROR
    monkeypatch.setattr(forum_mod, 'SECONDS_BEFORE_SECOND_TRY', 12.5)
    sleep = asyncio.sleep

    async def repair_during_the_pause(seconds, *args):
        if seconds == 12.5:
            faults.clear()
        await sleep(0, *args)

    monkeypatch.setattr(asyncio, 'sleep', repair_during_the_pause)

    assert sync_ids(configured) == [1]


def test_noted_discussion_without_an_answer_costs_one_request(fake_moodle, configured, faults):
    make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    faults[2] = Response('Timeout', status=408)

    assert count_requests(fake_moodle, configured)[1] == [2]


@pytest.mark.parametrize('answer', [Response('Too many', status=429), moodle_error('ex_unabletolock', 'x')])
def test_short_overload_at_a_noted_discussion_does_not_end_the_run(
    fake_moodle, configured, faults, monkeypatch, answer
):
    make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    faults[2] = answer
    fake_moodle.calls.clear()
    sleep = asyncio.sleep

    async def end_overload(_seconds, *args):
        if fake_moodle.calls_of(READING):
            faults.clear()
        await sleep(0, *args)

    monkeypatch.setattr(asyncio, 'sleep', end_overload)

    assert sync_ids(configured) == [2]


@pytest.mark.parametrize('comes_back', [True, False])
def test_missing_answer_is_noted_only_if_the_list_still_answers(
    fake_moodle, configured, faults, monkeypatch, comes_back
):
    make_forum(fake_moodle, faults, 2)
    post = RequestHelper.async_post_with_server_time
    is_network_lost = False

    async def lose_network(self, function, data=None, *args, **kwargs):
        nonlocal is_network_lost
        if function == READING and data['discussionid'] == 2:
            is_network_lost = not comes_back
            raise ConnectionError('Connection error: timeout')
        if is_network_lost:
            raise ConnectionError('Connection error: no network')
        return await post(self, function, data, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(RequestHelper, 'async_post_with_server_time', lose_network)
        if comes_back:
            first = sync_ids(configured)
        else:
            first = []
            with pytest.raises(ConnectionError, match='no network'):
                sync(*configured)

    assert first == ([1] if comes_back else [])
    assert sync_ids(configured) == ([2] if comes_back else [1, 2])


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize('code', ['requireloginerror', 'errorcoursecontextnotvalid'])
def test_missing_permission_leaves_the_forum_for_the_next_run(fake_moodle, configured, faults, caplog, code, run):
    make_forum(fake_moodle, faults, 2)
    faults[2] = moodle_error(code, 'x')
    first = sync_ids(configured, run)
    faults.clear()

    assert first == []
    assert "The forum 'Questions' is left for the next run" in caplog.text
    assert 'is skipped' not in caplog.text
    assert sync_ids(configured) == [1, 2]


@pytest.mark.parametrize(
    ('answer', 'tries', 'extra_pages'),
    [
        (CODING_ERROR, 1, 0),
        (moodle_error('x', 'x'), 2, 1),
        ({'x': 1}, 2, 1),
        ({'posts': None}, 2, 1),
        (SERVER_ERROR, 2, 1),
    ],
)
def test_requests_for_broken_discussions(fake_moodle, configured, faults, wait, answer, tries, extra_pages):
    make_forum(fake_moodle, faults, 15)
    everything = list(range(1, 16))
    healthy = count_requests(fake_moodle, configured, lambda *args: preview_ids(args))
    faults.update(dict.fromkeys(everything, answer))

    first = count_requests(fake_moodle, configured)
    wait(60)
    second = count_requests(fake_moodle, configured)
    wait(60)
    third = count_requests(fake_moodle, configured)
    wait(8 * DAY)
    on_day_8 = [count_requests(fake_moodle, configured)[1] for _ in range(4)]

    assert healthy == (2, everything)
    # The list is checked after ten doubts, and again at the end for the other five.
    assert first == (2 + 2 * extra_pages, sorted(everything * tries))
    assert second == (2, everything[:10])
    assert len(third[1]) == 10
    assert set(second[1]) | set(third[1]) == set(everything)
    assert [len(asked) for asked in on_day_8] == [10, 5, 0, 0]


def test_tries_go_on_once_a_day_without_an_end(fake_moodle, configured, faults, wait):
    make_forum(fake_moodle, faults, 2)
    faults[1] = CODING_ERROR
    sync(*configured)
    wait(400 * DAY)
    tries = []
    for _ in range(3):
        tries += [count_requests(fake_moodle, configured)[1] for _ in range(2)]
        wait(DAY - 600)
    faults.clear()

    assert tries == [[1], []] * 3
    assert sync_ids(configured) == [1]


def test_clock_of_the_server_counts_although_an_empty_forum_has_none(fake_moodle, configured, faults, monkeypatch):
    make_forum(fake_moodle, faults, 2)
    add_second_forum(fake_moodle, {1, 2})
    faults[1] = CODING_ERROR
    server_time = int(time.time()) + 10 * DAY
    monkeypatch.setattr(RequestHelper, '_parse_server_time', staticmethod(lambda _header: server_time))
    sync(*configured)
    server_time += 8 * DAY

    assert [count_requests(fake_moodle, configured)[1] for _ in range(2)] == [[1], []]


def test_noted_discussion_is_no_reason_to_ask_for_the_list_again_in_a_full_sync(fake_moodle, configured, faults):
    make_forum(fake_moodle, faults, 2)
    faults[2] = SERVER_ERROR
    sync(*configured)
    after_unclear_error = count_requests(fake_moodle, configured, full_sync)
    faults[2] = CODING_ERROR

    assert after_unclear_error == count_requests(fake_moodle, configured, full_sync) == (2, [1, 2])


def test_discussion_of_a_moodle_before_3_7_arrives_after_its_repair(fake_moodle, configured, faults):
    forum = make_forum(fake_moodle, faults, 2)
    forum.answer_like_moodle_3_6()
    function = 'mod_forum_get_forum_discussion_posts'
    read = fake_moodle.ws[function]
    fake_moodle.ws[function] = lambda form: CODING_ERROR if form['discussionid'] == '1' else read(form)
    first = sync_ids(configured)
    for number in range(20, 32):
        forum.add_discussion(number, CREATED + number)
    sync(*configured)
    fake_moodle.ws[function] = read

    assert first == [2]
    assert sync_ids(configured) == [1]
    assert sync_ids(configured) == []


def test_ids_and_times_that_moodle_sends_as_text_cost_no_post(fake_moodle, configured):
    Forum(fake_moodle, 2)
    read = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: {
        'posts': [
            {**post, 'id': str(post['id']), 'timecreated': str(post['timecreated'])} for post in read(form)['posts']
        ]
    }
    first = sync_ids(configured)
    saved = changed_files(StateRecorder(*configured).get_stored_files())

    assert first == [1, 2]
    assert {CREATED + 1, CREATED + 2} <= {file.content_timemodified for file in saved}
    assert sync_ids(configured) == []


@pytest.mark.parametrize('value', ['9' * 30, '-5', '1.5', 'x', True])
def test_unusable_time_is_a_fault_of_the_discussion(fake_moodle, configured, faults, value):
    make_forum(fake_moodle, faults, 2)
    faults[2] = {'posts': [{'id': 2, 'message': 'x', 'timecreated': value}]}
    first = sync_ids(configured)
    faults.clear()

    assert first == [1]
    assert sync_ids(configured) == [2]


@pytest.mark.parametrize(
    'damage',
    [
        {'attachments': [{'filename': '', 'url': 'https://moodle.invalid/a.pdf'}]},
        {'attachments': [{'filename': 'a.pdf', 'url': ''}]},
        {'attachments': 5},
        {'timecreated': 'x'},
        {'id': None},
    ],
)
@pytest.mark.parametrize('run', [sync, full_sync])
def test_damaged_post_costs_only_itself(fake_moodle, configured, faults, caplog, damage, run):
    forum = make_forum(fake_moodle, faults, 2)
    forum.add_reply(2, 50, CREATED + 50)
    read = fake_moodle.ws[READING]

    def damage_first_post(form):
        answer = read(form)
        if form['discussionid'] == '2':
            answer['posts'][0].update(damage)
        return answer

    fake_moodle.ws[READING] = damage_first_post
    first = sync_ids(configured, run)
    second = sync_ids(configured)
    for number in range(20, 32):
        forum.add_discussion(number, CREATED + 100 + number)
    newer_ones = sync_ids(configured)
    fake_moodle.ws[READING] = read

    assert first == [1, 50]
    assert second == []
    assert "The discussion 'Task 2' in the forum 'Questions' is incomplete" in caplog.text
    assert newer_ones == list(range(20, 32))
    assert sync_ids(configured) == [2]
    assert sync_ids(configured) == []


@pytest.fixture
def moved_discussion(fake_moodle, configured, faults):
    "It was skipped, then a teacher moved it below the newer ones of the forum `News`."
    forum = make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    ids_in_news = set(range(20, 34))
    for number in ids_in_news:
        forum.add_discussion(number, CREATED + number)
    forums = add_second_forum(fake_moodle, ids_in_news)
    sync(*configured)
    ids_in_news.add(2)
    return forums


def test_post_gets_into_the_forum_where_its_discussion_is_now(fake_moodle, configured, faults, moved_discussion):
    "The new forum does not read it, because it is below the posts that are saved there."
    faults.clear()
    changes, _ = sync(*configured)

    assert ids_of_posts(changes) == [2]
    assert {file.module_id for file in changed_files(changes)} == {602}


@pytest.mark.parametrize('reason', ['deleted', 'excluded'])
def test_discussion_that_moved_arrives_although_its_first_forum_is_not_read(
    fake_moodle, configured, faults, wait, moved_discussion, reason
):
    if reason == 'deleted':
        del moved_discussion[0]
    else:
        configured[0].set_property('options_of_courses', {'101': {'excluded_sections': [11]}})
    wait(DAY)
    while_broken = [count_requests(fake_moodle, configured)[1] for _ in range(2)]
    faults.clear()
    wait(DAY)
    preview = preview_ids(configured)
    changes, _ = sync(*configured)

    assert while_broken == [[2], []]
    assert preview == ids_of_posts(changes) == [2]
    assert {file.module_id for file in changed_files(changes)} == {602}
    assert count_requests(fake_moodle, configured) == (1, [])
    assert load_note(fake_moodle, configured) == {}


def test_discussion_waits_if_its_new_forum_is_refused(fake_moodle, configured, faults, wait, moved_discussion):
    "Otherwise its newer post would hide what the refused list has."
    del moved_discussion[0]
    faults.clear()
    wait(DAY)
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = moodle_error('x', 'x')
    while_refused = sync_ids(configured)
    fake_moodle.ws[LISTING] = list_discussions
    wait(DAY)

    assert while_refused == []
    assert sync_ids(configured) == [2]


def test_discussion_that_was_deleted_with_its_forum_is_forgotten(
    fake_moodle, configured, faults, wait, caplog, moved_discussion
):
    caplog.set_level('INFO')
    del moved_discussion[0]
    faults[2] = GONE
    wait(DAY)
    sync(*configured)

    assert "'Task 2' in the forum 'Questions' does not exist on Moodle any more" in caplog.text
    assert load_note(fake_moodle, configured) == {}


def test_discussion_of_a_course_that_is_not_read_is_not_asked_for(fake_moodle, configured, faults, wait):
    make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    untick_course(fake_moodle, configured)
    wait(DAY)
    while_unticked = count_requests(fake_moodle, configured)
    tick_course_again(fake_moodle, configured)
    faults.clear()

    assert while_unticked == (0, [])
    assert sync_ids(configured) == [2]


def test_full_sync_is_advised_if_moodle_does_not_tell_the_new_forum(
    fake_moodle, configured, faults, wait, caplog, moved_discussion
):
    del moved_discussion[0]
    faults.clear()
    read = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: {'posts': read(form)['posts']}
    wait(DAY)
    arrived = [sync_ids(configured) for _ in range(2)]
    warnings = caplog.text.count('run a full sync')
    wait(DAY)
    arrived.append(sync_ids(configured, full_sync))
    wait(DAY)
    sync(*configured)

    assert arrived == [[], [], [2]]
    assert warnings == caplog.text.count('run a full sync') == 1
    assert load_note(fake_moodle, configured) == {}


@pytest.mark.parametrize('change', ['another user', 'two years'])
def test_note_lives_as_long_as_the_saved_posts(fake_moodle, configured, faults, wait, change):
    forum = make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    for number in range(20, 32):
        forum.add_discussion(number, CREATED + number)
    sync(*configured)
    if change == 'another user':
        fake_moodle.user_id += 1
    else:
        untick_course(fake_moodle, configured)
        wait(730 * DAY)
        sync(*configured)
        tick_course_again(fake_moodle, configured)
    faults.clear()

    assert sync_ids(configured) == [2]


def test_note_of_another_site_is_not_used(tmp_path):
    path = str(tmp_path / 'state.db')
    stores = [AnswerStore(path, f'https://{name}.example/', 7).for_all_users() for name in ('a', 'b')]
    stores[0].save(NO_ACTIVITY, 'skipped_discussions', {'2': {}}, 0, True)

    assert stores[0].load(NO_ACTIVITY, 'skipped_discussions').answer == {'2': {}}
    assert stores[1].load(NO_ACTIVITY, 'skipped_discussions') is None


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize('reason', ['excluded', 'hidden', 'refused'])
def test_old_forum_gets_no_post_while_the_new_one_is_not_read(
    fake_moodle, configured, faults, wait, caplog, moved_discussion, reason, run
):
    "Also if the discussion is newer than all posts of the new forum, which would then bring it once more."
    faults.clear()
    list_discussions = fake_moodle.ws[LISTING]
    news = moved_discussion[1]
    if reason == 'excluded':
        configured[0].set_property('options_of_courses', {'101': {'excluded_sections': [12]}})
    elif reason == 'hidden':
        moved_discussion.remove(news)
    else:
        fake_moodle.ws[LISTING] = lambda form: (
            moodle_error('x', 'x') if form['forumid'] == '3' else list_discussions(form)
        )
    caplog.clear()
    caplog.set_level('DEBUG')
    while_not_read = [sync_ids(configured, run) for _ in range(2)]
    texts = caplog.text
    configured[0].set_property('options_of_courses', {})
    fake_moodle.ws[LISTING] = list_discussions
    if reason == 'hidden':
        moved_discussion.append(news)
    wait(DAY)
    changes, _ = sync(*configured)

    assert while_not_read == [[], []]
    assert 'run a full sync' not in texts
    assert "The posts of the skipped discussion 'Task 2' wait" in texts
    assert ids_of_posts(changes) == [2]
    assert {file.module_id for file in changed_files(changes)} == {602}
    assert sync_ids(configured, full_sync) == []


def test_discussion_of_a_forum_that_is_in_no_read_course_is_not_saved(
    fake_moodle, configured, faults, moved_discussion
):
    "Another Moodle can have the same id, if the address of the Moodle was wrong for a while."
    faults.clear()
    read = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: {**read(form), 'forumid': 77}

    assert sync_ids(configured) == []


def test_ten_discussions_without_a_read_forum_do_not_block_the_others(fake_moodle, configured, faults, wait):
    make_forum(fake_moodle, faults, 11)
    faults.update(dict.fromkeys(range(1, 12), CODING_ERROR))
    sync(*configured)
    faults.clear()
    configured[0].set_property('options_of_courses', {'101': {'excluded_sections': [12]}})
    add_second_forum(fake_moodle, set(range(1, 11)))
    wait(60)
    first = sync_ids(configured)
    wait(60)

    assert first == []
    assert sync_ids(configured) == [11]


@pytest.mark.parametrize('is_old_forum_read', [True, False])
def test_forum_that_moodle_does_not_name(fake_moodle, configured, faults, wait, moved_discussion, is_old_forum_read):
    faults.clear()
    read = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: {'posts': read(form)['posts']}
    if not is_old_forum_read:
        del moved_discussion[0]
        wait(DAY)
    changes, _ = sync(*configured)

    assert ids_of_posts(changes) == ([2] if is_old_forum_read else [])
    assert {file.module_id for file in changed_files(changes)} == ({601} if is_old_forum_read else set())


@pytest.mark.parametrize(('run', 'is_advised'), [(sync, True), (full_sync, False)])
def test_full_sync_that_did_not_find_the_discussion_advises_no_other_one(
    fake_moodle, configured, faults, wait, caplog, moved_discussion, run, is_advised
):
    moved_discussion.clear()
    faults.clear()
    read = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: {'posts': read(form)['posts']}
    wait(DAY)
    run(*configured)

    assert ('run a full sync' in caplog.text) == is_advised


def test_forum_that_lists_the_discussion_gets_its_posts_if_moodle_names_none(
    fake_moodle, configured, faults, moved_discussion
):
    list_discussions = fake_moodle.ws[LISTING]
    faults.clear()
    read = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: {'posts': read(form)['posts']}
    # A pinned discussion is on the first page.
    fake_moodle.ws[LISTING] = lambda form: {
        'discussions': sorted(
            list_discussions({**form, 'page': 0, 'perpage': 50})['discussions'],
            key=lambda item: item['discussion'] != 2,
        )[:10]
        if form['page'] == '0'
        else []
    }
    changes, _ = sync(*configured)

    assert ids_of_posts(changes) == [2]
    assert {file.module_id for file in changed_files(changes)} == {602}


def test_no_full_sync_is_advised_for_an_excluded_forum(fake_moodle, configured, faults, wait, caplog):
    forum = make_forum(fake_moodle, faults, 2)
    forum.answer_like_moodle_3_6()
    function = 'mod_forum_get_forum_discussion_posts'
    read = fake_moodle.ws[function]
    fake_moodle.ws[function] = lambda form: CODING_ERROR if form['discussionid'] == '2' else read(form)
    sync(*configured)
    fake_moodle.ws[function] = read
    configured[0].set_property('options_of_courses', {'101': {'excluded_sections': [11]}})
    arrived = []
    for run in (sync, full_sync, sync):
        wait(DAY)
        arrived += sync_ids(configured, run)

    assert arrived == []
    assert 'full sync' not in caplog.text


def test_forums_that_are_gone_are_asked_about_at_the_same_time(fake_moodle, configured, faults, wait):
    make_forum(fake_moodle, faults, 2)
    forums = add_second_forum(fake_moodle, {2})
    faults.update({1: CODING_ERROR, 2: CODING_ERROR})
    sync(*configured)
    forums.clear()
    wait(DAY)
    both_wait = threading.Barrier(2)

    def answer_together(_form):
        both_wait.wait(20)
        return CODING_ERROR

    fake_moodle.ws[READING] = answer_together
    sync(*configured)

    assert not both_wait.broken


def test_hidden_forum_has_a_text_of_its_own(fake_moodle, configured, faults, caplog):
    make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    faults[2] = moodle_error('requireloginerror', 'x')
    caplog.clear()
    sync(*configured)

    assert (
        'is skipped, because you can not open its forum at the moment. It is tried again in later runs' in caplog.text
    )
    assert 'Moodle does not send' not in caplog.text


def add_newer_discussions(forum):
    for number in range(20, 32):
        forum.add_discussion(number, CREATED + 100 + number)


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize('answer', [{'posts': [], 'forumid': 2}, {'posts': [{'id': 2, 'timecreated': None}]}])
@pytest.mark.parametrize('is_repaired_meanwhile', [True, False])
def test_discussion_that_the_student_can_not_see_for_a_while_arrives(
    fake_moodle, configured, faults, wait, caplog, run, answer, is_repaired_meanwhile
):
    "Recorded from Moodle 4.5: a discussion of another group has no posts. Before 4.0 they have no time."
    forum = make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    add_newer_discussions(forum)
    sync(*configured)
    subject = forum.subjects.pop(2)
    faults[2] = answer
    caplog.clear()
    while_hidden = [count_requests(fake_moodle, configured, sync)[1]]
    while_hidden.append(count_requests(fake_moodle, configured, sync)[1])
    wait(DAY)
    hidden_ids = sync_ids(configured, run)
    texts = [record.getMessage() for record in caplog.records if record.levelname == 'WARNING']
    forum.subjects[2] = subject
    if not is_repaired_meanwhile:
        faults[2] = CODING_ERROR
        wait(DAY)
        sync(*configured)
    faults.clear()
    wait(DAY)

    assert while_hidden == [[2], []]
    assert hidden_ids == []
    assert texts == []
    assert sync_ids(configured) == [2]
    assert sync_ids(configured) == []
    assert load_note(fake_moodle, configured) == {}


def test_discussion_that_is_listed_again_is_asked_for_at_once(fake_moodle, configured, faults):
    forum = make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    add_newer_discussions(forum)
    sync(*configured)
    subject = forum.subjects.pop(2)
    faults[2] = {'posts': [], 'forumid': 2}
    while_hidden = sync_ids(configured)
    faults.clear()
    forum.subjects[2] = subject
    forum.add_reply(2, 50, CREATED + 300)

    assert while_hidden == []
    assert sync_ids(configured) == [2, 50]


def test_post_that_a_filter_leaves_out_is_asked_for_once_a_day_after_a_week(fake_moodle, configured, faults, wait):
    forum = make_forum(fake_moodle, faults, 2)
    read = fake_moodle.ws[READING]

    def name_author_like_an_excluded_file(form):
        answer = read(form)
        for post in answer.get('posts', []):
            post['author'] = {'fullname': 'A.exe' if post['id'] == 2 else 'A'}
        return answer

    fake_moodle.ws[READING] = name_author_like_an_excluded_file
    configured[0].set_property('exclude_file_extensions', ['exe'])
    faults[2] = CODING_ERROR
    sync(*configured)
    add_newer_discussions(forum)
    sync(*configured)
    faults.clear()
    arrived = sync_ids(configured)
    in_first_week = [count_requests(fake_moodle, configured)[1] for _ in range(2)]
    wait(8 * DAY)
    later = [count_requests(fake_moodle, configured)[1] for _ in range(2)]

    assert arrived == []
    assert in_first_week == [[2], [2]]
    assert later == [[2], []]


@pytest.mark.parametrize('sees', ['nothing', 'the first post', 'all but a private reply'])
@pytest.mark.parametrize('is_repaired', [True, False])
def test_success_of_another_user_does_not_end_the_search(fake_moodle, configured, faults, wait, sees, is_repaired):
    forum = make_forum(fake_moodle, faults, 2)
    forum.add_reply(2, 50, CREATED + 50)
    forum.add_reply(2, 51, CREATED + 51)
    faults[2] = CODING_ERROR
    sync(*configured)
    add_newer_discussions(forum)
    sync(*configured)
    if is_repaired:
        faults.clear()
    visible_ids = {'nothing': [], 'the first post': [2], 'all but a private reply': [2, 51]}[sees]
    read = fake_moodle.ws[READING]

    def read_as_this_user(form):
        if fake_moodle.user_id == 7 or form['discussionid'] != '2':
            return read(form)
        # Only the posts that the other user sees can break the answer.
        answer = {'posts': forum._posts(2), 'forumid': 2}
        return {**answer, 'posts': [post for post in answer['posts'] if post['id'] in visible_ids]}

    fake_moodle.ws[READING] = read_as_this_user
    fake_moodle.user_id = 8
    of_other_user = sync_ids(configured)
    requests_after_it = [count_requests(fake_moodle, configured)[1]]
    wait(DAY)
    requests_after_it.append(count_requests(fake_moodle, configured)[1])
    fake_moodle.user_id = 7
    faults.clear()
    wait(DAY)

    assert of_other_user == visible_ids
    assert requests_after_it == [[], [] if visible_ids else [2]]
    assert sync_ids(configured) == [post_id for post_id in (2, 50, 51) if post_id not in visible_ids]
    wait(DAY)
    assert count_requests(fake_moodle, configured) == (1, [])


def test_reply_arrives_at_once_for_a_user_who_has_everything(fake_moodle, configured, faults):
    "Only the first user still misses something."
    forum = make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    faults.clear()
    fake_moodle.user_id = 8
    first = sync_ids(configured)
    sync(*configured)
    forum.add_reply(2, 50, CREATED + 200)

    assert first == [2]
    assert sync_ids(configured) == [50]


def test_new_fault_is_tried_in_each_sync_although_another_user_waits_for_long(fake_moodle, configured, faults, wait):
    forum = make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    faults.clear()
    fake_moodle.user_id = 8
    sync(*configured)
    wait(30 * DAY)
    forum.add_reply(2, 50, CREATED + 200)
    faults[2] = CODING_ERROR
    sync(*configured)

    assert [count_requests(fake_moodle, configured)[1] for _ in range(2)] == [[2], [2]]


def test_full_sync_leaves_newer_posts_of_a_skipped_discussion_for_the_next_run(fake_moodle, configured, faults):
    "Another discussion can have an older one that the list did not show yet."
    forum = make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    faults.clear()
    forum.add_reply(2, 50, int(time.time()) + 600)
    subject = forum.subjects[2]
    list_discussions = fake_moodle.ws[LISTING]

    def list_without_it(form):
        forum.subjects.pop(2, None)
        answer = list_discussions(form)
        forum.subjects[2] = subject
        return answer

    fake_moodle.ws[LISTING] = list_without_it
    first = sync_ids(configured, full_sync)
    fake_moodle.ws[LISTING] = list_discussions

    assert first == [2]
    assert sync_ids(configured) == [50]


@pytest.mark.parametrize('run', [sync, full_sync])
def test_discussions_of_a_refused_forum_are_not_asked_for(fake_moodle, configured, faults, wait, run):
    make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    wait(DAY)
    fake_moodle.ws[LISTING] = moodle_error('x', 'x')

    assert count_requests(fake_moodle, configured, run) == (1, [])


def test_user_who_was_refused_later_gets_his_posts_too(fake_moodle, configured, faults):
    forum = make_forum(fake_moodle, faults, 2)
    forum.add_reply(2, 50, CREATED + 50)
    faults[2] = CODING_ERROR
    sync(*configured)
    fake_moodle.user_id = 8
    sync(*configured)
    add_newer_discussions(forum)
    sync(*configured)
    read = fake_moodle.ws[READING]

    def hide_reply_from_first_user(form):
        answer = read(form)
        return {**answer, 'posts': [post for post in answer['posts'] if fake_moodle.user_id == 8 or post['id'] != 50]}

    fake_moodle.ws[READING] = hide_reply_from_first_user
    faults.clear()
    fake_moodle.user_id = 7
    first = sync_ids(configured)
    sync(*configured)
    fake_moodle.user_id = 8

    assert first == [2]
    assert sync_ids(configured) == [50]


def damage_reply(site, reply_id):
    "@return: A function that repairs it"
    read = site.ws[READING]

    def read_with_damage(form):
        answer = read(form)
        for post in answer.get('posts') or []:
            if post['id'] == reply_id:
                post['timecreated'] = 'x'
        return answer

    site.ws[READING] = read_with_damage
    return lambda: site.ws.update({READING: read})


def test_damaged_newest_post_arrives_although_the_note_gets_lost(fake_moodle, configured, faults):
    forum = make_forum(fake_moodle, faults, 2)
    forum.add_reply(2, 50, CREATED + 50)
    forum.add_discussion(20, CREATED + 60)
    repair = damage_reply(fake_moodle, 50)
    first = sync_ids(configured)
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        connection.execute("UPDATE remembered_answers SET answer = 'x' WHERE request = 'skipped_discussions'")
    connection.close()
    repair()

    assert first == [1, 2, 20]
    assert sync_ids(configured) == [50]


@pytest.mark.parametrize(('run', 'pages'), [(sync, 1), (full_sync, 2)])
def test_damaged_post_is_no_reason_to_ask_for_the_list_again(fake_moodle, configured, faults, run, pages):
    forum = make_forum(fake_moodle, faults, 2)
    forum.add_reply(2, 50, CREATED + 50)
    damage_reply(fake_moodle, 50)

    assert count_requests(fake_moodle, configured, run) == (pages, [1, 2])


def test_hidden_answer_below_newer_ones_arrives_after_the_repair(fake_moodle, configured, faults, wait):
    "The student has answered just now, so Moodle shows the other answers soon."
    forum = make_forum(fake_moodle, faults, 2)
    fake_moodle.ws['mod_forum_get_forums_by_courses'][0]['type'] = 'qanda'
    now = int(time.time())
    forum.add_reply(2, 50, now - 60)
    forum.add_reply(2, 51, now - 50)
    faults[2] = CODING_ERROR
    sync(*configured)
    for number in range(20, 32):
        forum.add_discussion(number, now + number - 40)
    sync(*configured)
    faults.clear()
    read = fake_moodle.ws[READING]

    def hide_answer(form):
        answer = read(form)
        for post in answer['posts']:
            post['author'] = {'id': 7 if post['id'] == 51 else 9}
        return {**answer, 'posts': [post for post in answer['posts'] if post['id'] != 50]}

    fake_moodle.ws[READING] = hide_answer
    first = sync_ids(configured)
    fake_moodle.ws[READING] = read
    wait(3600)

    assert first == [2, 51]
    assert sync_ids(configured) == [50]


@pytest.mark.parametrize('seed', range(8))
def test_every_post_of_a_random_history_arrives_once(fake_moodle, configured, faults, monkeypatch, wait, seed):
    chance = random.Random(seed)
    forum = make_forum(fake_moodle, faults, 3)
    posts = {1, 2, 3}
    written = CREATED + 100
    arrived = []
    answers = [CODING_ERROR, DATABASE_ERROR, SERVER_ERROR, {'posts': None}]
    for _ in range(12):
        # A post of the same second as the last one that a sync has read is not noticed.
        written += 1
        for _ in range(chance.choice([0, 1, 3, 12])):
            written += chance.choice([0, 1, 50])
            new_id = max(posts) + 1
            action = chance.choice(['discussion', 'reply', 'private reply'])
            number = chance.choice(list(forum.subjects))
            if action == 'discussion':
                forum.add_discussion(new_id, written)
                posts.add(new_id)
            else:
                forum.add_reply(number, new_id, written, is_private=action == 'private reply')
                posts |= {new_id} if action == 'reply' else set()
        numbers = list(forum.subjects)
        for number in chance.sample(numbers, min(len(numbers), chance.choice([0, 1, 4]))):
            faults[number] = chance.choice(answers)
        for number in chance.sample(list(faults), chance.randint(0, len(faults))):
            del faults[number]
        forum.pinned = set(chance.sample(numbers, chance.choice([0, 0, 2])))
        wait(chance.choice([0, 3600, 2 * DAY]))
        run = chance.choice(['sync', 'sync', 'sync', 'full sync', 'preview', 'interrupted'])
        if run == 'preview':
            preview_ids(configured)
        elif run == 'interrupted':
            with monkeypatch.context() as patch:
                patch.setattr(StateRecorder, 'changes_of_new_version', refuse)
                with pytest.raises(sqlite3.OperationalError):
                    sync(*configured)
        else:
            arrived += sync_ids(configured, full_sync if run == 'full sync' else sync)
    faults.clear()
    for _ in range(len(forum.subjects) // 10 + 2):
        wait(DAY)
        arrived += sync_ids(configured)

    assert sorted(arrived) == sorted(posts)
    assert load_note(fake_moodle, configured) == {}


class HistoryOfTwoForums:
    """
    Two users take turns with one archive. Only a skipped discussion moves, is hidden from a user or gets a private
    reply: otherwise a normal sync can miss or repeat a post although Moodle has no fault (docs/gaps.md G2).
    """

    USERS = (7, 8)

    def __init__(self, site, configured, faults, seed):
        self.site = site
        self.configured = configured
        self.faults = faults
        self.chance = random.Random(seed)
        self.forum = make_forum(site, faults, 3)
        self.ids_in_news = set()
        self.forums = add_second_forum(site, self.ids_in_news)
        self.all_forums = list(self.forums)
        self.posts = {1, 2, 3}
        self.private_posts = set()
        self.damaged_posts = set()
        self.hidden = set()
        self.refused_forum = None
        self.time = CREATED + 100
        self._list, self._read = site.ws[LISTING], site.ws[READING]
        site.ws.update({LISTING: self._list_for_user, READING: self._read_for_user})

    def _list_for_user(self, form):
        if form['forumid'] == self.refused_forum:
            return moodle_error('x', 'x')
        subjects = self.forum.subjects
        self.forum.subjects = {
            number: text for number, text in subjects.items() if (number, self.site.user_id) not in self.hidden
        }
        try:
            return self._list(form)
        finally:
            self.forum.subjects = subjects

    def _read_for_user(self, form):
        answer = self._read(form)
        if 'forumid' not in answer:
            return answer
        if (int(form['discussionid']), self.site.user_id) in self.hidden:
            return {**answer, 'posts': []}
        unseen_ids = self.private_posts if self.site.user_id == 7 else set()
        posts = [post for post in answer['posts'] if post['id'] not in unseen_ids]
        for post in posts:
            if post['id'] in self.damaged_posts:
                post['timecreated'] = 'x'
        return {**answer, 'posts': posts}

    def load_saved_ids(self):
        files = changed_files(StateRecorder(*self.configured).get_stored_files())
        texts = [file for file in files if file.content_type == 'description']
        return sorted(int(file.content_filename[1:].split(']')[0]) for file in texts)

    def _write(self, note):
        # A post of the same second as the last one that a sync has read is not noticed.
        self.time += 1
        refused_ids = [int(number) for number, entry in note.items() if entry['posts_of_users'].get('8', []) is None]
        for _ in range(self.chance.choice([0, 1, 3, 12])):
            self.time += self.chance.choice([0, 1, 50])
            new_id = max(self.posts) + 1
            self.posts.add(new_id)
            action = self.chance.choice(['discussion', 'reply', 'private reply'])
            if action == 'discussion':
                self.forum.add_discussion(new_id, self.time)
                self.ids_in_news |= {new_id} if self.chance.random() < 0.5 else set()
            elif action == 'private reply' and refused_ids:
                self.forum.add_reply(self.chance.choice(refused_ids), new_id, self.time)
                self.private_posts.add(new_id)
            else:
                self.forum.add_reply(self.chance.choice(list(self.forum.subjects)), new_id, self.time)

    def _break_and_repair(self):
        numbers = list(self.forum.subjects)
        for number in self.chance.sample(numbers, min(len(numbers), self.chance.choice([0, 1, 4]))):
            self.faults[number] = self.chance.choice([CODING_ERROR, DATABASE_ERROR, SERVER_ERROR, {'posts': None}])
        for number in self.chance.sample(list(self.faults), self.chance.randint(0, len(self.faults))):
            del self.faults[number]
        self.damaged_posts = set(self.chance.sample(sorted(self.posts), self.chance.choice([0, 0, 2])))

    def _move_and_hide(self, note):
        saved_ids = set(self.load_saved_ids())
        for number in map(int, note):
            posts = {number, *(post_id for post_id, _ in self.forum.replies.get(number, []))}
            if not posts & saved_ids and self.chance.random() < 0.3:
                self.ids_in_news ^= {number}
        self.hidden = {(int(number), user) for number in note for user in self.USERS if self.chance.random() < 0.2}

    def _change_forums(self):
        config = self.configured[0]
        states = [self.chance.choice(['read', 'read', 'read', 'hidden', 'refused', 'excluded']) for _ in range(2)]
        self.forums[:] = [forum for forum, state in zip(self.all_forums, states, strict=True) if state != 'hidden']
        self.refused_forum = {('refused', 'read'): '2', ('read', 'refused'): '3'}.get(tuple(states))
        excluded = [number for number, state in zip((11, 12), states, strict=True) if state == 'excluded']
        config.set_property('options_of_courses', {'101': {'excluded_sections': excluded}})

    def go_on(self):
        note = load_note(self.site, self.configured)
        self._write(note)
        self._break_and_repair()
        self._move_and_hide(note)
        self._change_forums()
        self.site.user_id = self.chance.choice(self.USERS)

    def repair_everything(self):
        self.faults.clear()
        self.damaged_posts = set()
        self.hidden = set()
        self.refused_forum = None
        self.forums[:] = self.all_forums
        self.configured[0].set_property('options_of_courses', {})


@pytest.mark.parametrize('seed', range(8))
def test_every_post_of_a_random_history_with_two_forums_and_users_is_saved_once(
    fake_moodle, configured, faults, monkeypatch, wait, seed
):
    history = HistoryOfTwoForums(fake_moodle, configured, faults, seed)
    chance = history.chance
    sync(*configured)
    for _ in range(12):
        history.go_on()
        wait(chance.choice([0, 3600, 2 * DAY]))
        run = chance.choice(['sync', 'sync', 'sync', 'full sync', 'preview', 'changes_of_new_version', 'save'])
        if run == 'preview':
            preview_ids(configured)
        elif run in ('sync', 'full sync'):
            sync(*configured) if run == 'sync' else full_sync(*configured)
        else:
            # The run is stopped, or no note can be stored.
            with monkeypatch.context() as patch, contextlib.suppress(sqlite3.OperationalError):
                patch.setattr(StateRecorder if run != 'save' else AnswerStore, run, refuse)
                sync(*configured)
    history.repair_everything()
    for user_id in (7, 8, 7, 8):
        fake_moodle.user_id = user_id
        for _ in range(len(history.forum.subjects) // 10 + 2):
            wait(DAY)
            sync(*configured)

    assert history.load_saved_ids() == sorted(history.posts)
    assert load_note(fake_moodle, configured) == {}
