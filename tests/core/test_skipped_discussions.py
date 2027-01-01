"""A discussion that Moodle does not send costs only itself, and its posts arrive once when Moodle sends them again."""

import asyncio
import random
import sqlite3
from dataclasses import replace

import pytest
from werkzeug import Response

from moodle_dl.answer_store import AnswerStore
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.mods.forum import ForumMod
from moodle_dl.moodle.moodle_service import MoodleService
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
WEB_PAGE = Response('<html>Fatal error</html>', content_type='text/html')


@pytest.fixture
def configured(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_forums=True)


@pytest.fixture
def faults():
    "What Moodle answers instead of the posts, by the id of the discussion, see make_forum()"
    return {}


def make_forum(site, faults, posts):
    forum = Forum(site, posts)
    read = site.ws[READING]
    site.ws[READING] = lambda form: faults.get(int(form['discussionid'])) or read(form)
    return forum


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
    store = AnswerStore(database.db_file, configured[0].get_moodle_URL().url_base, site.user_id)
    stored = store.load(601, 'skipped_discussions')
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
    assert f'Forum discussions that Moodle did not send in this run: {len(broken)}.' in caplog.text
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
def test_discussion_that_moved_to_another_forum_arrives_once(fake_moodle, configured, faults, monkeypatch, run, first):
    make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    faults.clear()
    fake_moodle.course_contents[101].append(section(12, 'Week 2', [{'id': 602, 'name': 'News', 'modname': 'forum'}]))
    fake_moodle.ws['mod_forum_get_forums_by_courses'] = [
        {'id': 2, 'course': 101, 'cmid': 601, 'name': 'Questions'},
        {'id': 3, 'course': 101, 'cmid': 602, 'name': 'News'},
    ]
    list_discussions = fake_moodle.ws[LISTING]
    forum_of_discussion = {1: '2', 2: '3'}
    fake_moodle.ws[LISTING] = lambda form: {
        'discussions': [
            item
            for item in list_discussions(form)['discussions']
            if forum_of_discussion[item['discussion']] == form['forumid']
        ]
    }
    load_forum = ForumMod._load_unless_forum_is_refused
    is_first_one_loaded = asyncio.Event()

    async def load_one_after_the_other(load_function, forum):
        if forum['id'] != first:
            await is_first_one_loaded.wait()
        await load_forum(load_function, forum)
        is_first_one_loaded.set()

    with monkeypatch.context() as patch:
        patch.setattr(ForumMod, '_load_unless_forum_is_refused', staticmethod(load_one_after_the_other))
        arrived = sync_ids(configured, run)

    assert arrived == [2]
    assert sync_ids(configured) == []


@pytest.mark.parametrize(
    'note', ['{"2": 5}', '{"2": {}}', '{"2": {"subject": 5, "first_failure": "x", "last_try": [], "post_ids": ["x"]}}']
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

    assert sync_ids(configured) == [2]


def test_unreadable_note_is_reported(fake_moodle, configured, faults, caplog):
    make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    sync(*configured)
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        connection.execute("UPDATE remembered_answers SET answer = '{' WHERE request = 'skipped_discussions'")
    connection.close()
    caplog.clear()
    sync(*configured)

    assert 'What is known about activity 601 is damaged' in caplog.text


@pytest.mark.parametrize('run', [sync, full_sync])
@pytest.mark.parametrize('method', ['load', 'save'])
def test_forum_is_left_for_the_next_run_if_nothing_can_be_noted(
    fake_moodle, configured, faults, monkeypatch, caplog, method, run
):
    make_forum(fake_moodle, faults, 14)
    faults[2] = CODING_ERROR

    with monkeypatch.context() as patch:
        patch.setattr(AnswerStore, method, refuse)
        first = sync_ids(configured, run)
    second = sync_ids(configured, run)
    faults.clear()

    assert first == []
    assert 'its skipped discussions can not be noted' in caplog.text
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


def test_preview_does_not_end_the_search(fake_moodle, configured, faults):
    forum = make_forum(fake_moodle, faults, 2)
    faults[2] = CODING_ERROR
    preview_while_broken = preview_ids(configured)
    sync(*configured)
    for number in range(20, 32):
        forum.add_discussion(number, CREATED + number)
    sync(*configured)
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


@pytest.mark.parametrize('comes_back', [True, False])
def test_missing_answer_is_noted_only_if_the_list_still_answers(
    fake_moodle, configured, faults, monkeypatch, comes_back
):
    make_forum(fake_moodle, faults, 2)
    fetch_answer, fetch_page = ForumMod._fetch_answer_with_posts, ForumMod._fetch_page_of_discussions
    is_network_lost = False

    async def lose_network(self, discussion):
        nonlocal is_network_lost
        if discussion.discussion_id == 2:
            is_network_lost = not comes_back
            raise ConnectionError('Connection error: timeout')
        return await fetch_answer(self, discussion)

    async def fetch_page_if_connected(self, *args):
        if is_network_lost:
            raise ConnectionError('Connection error: no network')
        return await fetch_page(self, *args)

    with monkeypatch.context() as patch:
        patch.setattr(ForumMod, '_fetch_answer_with_posts', lose_network)
        patch.setattr(ForumMod, '_fetch_page_of_discussions', fetch_page_if_connected)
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
    [(CODING_ERROR, 1, 0), (moodle_error('x', 'x'), 2, 0), ({}, 1, 0), ({'posts': None}, 2, 0), (SERVER_ERROR, 2, 1)],
)
def test_requests_for_broken_discussions(fake_moodle, configured, faults, wait, answer, tries, extra_pages):
    make_forum(fake_moodle, faults, 15)
    everything = list(range(1, 16))
    healthy = count_requests(fake_moodle, configured, lambda *args: preview_ids(args))
    faults.update(dict.fromkeys(everything, answer or {'x': 1}))
    tries = tries if answer else 2

    first = count_requests(fake_moodle, configured)
    wait(60)
    second = count_requests(fake_moodle, configured)
    wait(60)
    third = count_requests(fake_moodle, configured)
    wait(8 * DAY)
    on_day_8 = [count_requests(fake_moodle, configured)[1] for _ in range(4)]

    assert healthy == (2, everything)
    assert first == (2 + extra_pages, sorted(everything * tries))
    assert second == (2 + extra_pages, everything[:10])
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


@pytest.mark.parametrize('seed', range(8))
def test_every_post_of_a_random_history_arrives_once(fake_moodle, configured, faults, monkeypatch, wait, seed):
    chance = random.Random(seed)
    forum = make_forum(fake_moodle, faults, 3)
    posts = {1, 2, 3}
    written = CREATED + 100
    arrived = []
    answers = [CODING_ERROR, moodle_error('x', 'x'), SERVER_ERROR, {'posts': None}]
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
