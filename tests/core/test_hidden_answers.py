"""Answers in question and answer forums arrive when Moodle shows them, and waiting for them costs few requests."""

import asyncio
import os
import sqlite3
import time
from dataclasses import replace
from pathlib import Path

import pytest

from moodle_dl.answer_store import AnswerStore
from moodle_dl.core.archive import load_old_files
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import sync as run_sync
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.answer_fields import MalformedAnswerError
from moodle_dl.moodle.mods.forum import ForumMod
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.moodle.saved_placeholders import replace_saved_placeholders
from tests.conftest import changed_files, load_configured
from tests.fake_forum import CREATED, names
from tests.fake_moodle import moodle_error
from tests.fake_question_forum import READING, STUDENT_ID, QuestionForum, make_placeholder

LISTING = 'mod_forum_get_forum_discussions'
DAY = 24 * 60 * 60
OWN, OTHER = 50, 70


@pytest.fixture
def configured(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, download_forums=True)


@pytest.fixture
def now():
    return int(time.time())


@pytest.fixture(params=[False, True], ids=['left out', 'placeholder'])
def sends_placeholders(request):
    return request.param


def sync(config, opts):
    "@return: The failed downloads"
    return run_sync(Session(opts, config), RunControl(), [])


def full_sync(config, opts):
    return sync(config, replace(opts, full_sync=True))


def preview(configured):
    asyncio.run(MoodleService(*configured).fetch_state(StateRecorder(*configured)))


def count_requests(site, configured, run=sync):
    "@return: How many pages of the list and how many discussions the sync asks for"
    site.calls.clear()
    run(*configured)
    return len(site.calls_of(LISTING)), len(site.calls_of(READING))


def execute(configured, *statements):
    connection = sqlite3.connect(StateRecorder(*configured).db_file)
    with connection:
        for statement in statements:
            connection.execute(statement)
    connection.close()


def forget_notes(configured):
    execute(configured, 'DELETE FROM remembered_answers')


def end_wait(monkeypatch):
    monkeypatch.setattr('moodle_dl.moodle.known_discussions.MAX_WAIT_SECONDS', 0)


def current_texts(configured):
    entries = changed_files(StateRecorder(*configured).get_stored_files())
    return sorted(entry.content_filename for entry in entries if entry.content_type == 'description')


def has_answer(workdir, post_id=OTHER):
    return f'answer{post_id}.pdf' in names(workdir) and any(f'[{post_id}] Robin' in name for name in names(workdir))


def answer_question(forum, now, number=1):
    "Somebody else has answered yesterday, the student now."
    forum.add_answer(number, OTHER, now - DAY)
    forum.add_own_answer(number, OWN, now)


def test_answer_arrives_with_its_file_when_it_becomes_visible(
    workdir, fake_moodle, configured, now, sends_placeholders
):
    forum = QuestionForum(fake_moodle, 3, sends_placeholders)
    answer_question(forum, now)
    sync(*configured)
    assert not has_answer(workdir)
    assert not any(f'[{OTHER}]' in name for name in names(workdir))

    forum.answers_are_visible_in.add(1)
    sync(*configured)

    assert has_answer(workdir)
    assert count_requests(fake_moodle, configured) == (1, 0)


def test_answer_arrives_from_a_moodle_before_3_7(workdir, fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 3)
    forum.answer_like_moodle_3_6()
    answer_question(forum, now)
    sync(*configured)
    assert not any(f'[{OTHER}]' in name for name in names(workdir))

    forum.answers_are_visible_in.add(1)
    sync(*configured)

    assert any(f'[{OTHER}]' in name for name in names(workdir))


def test_answer_arrives_although_many_newer_discussions_are_listed_before_it(workdir, fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 1)
    answer_question(forum, now - 100)
    sync(*configured)
    for number in range(2, 27):
        forum.add_discussion(number, now - 50 + number)
    sync(*configured)

    forum.answers_are_visible_in.add(1)
    sync(*configured)

    assert has_answer(workdir)
    assert count_requests(fake_moodle, configured) == (1, 0)


@pytest.mark.parametrize('number_of_questions', [3, 25])
def test_student_who_never_answers_costs_no_requests_for_discussions(
    fake_moodle, configured, number_of_questions, sends_placeholders
):
    forum = QuestionForum(fake_moodle, number_of_questions, sends_placeholders)
    for number in forum.subjects:
        forum.add_answer(number, 100 + number, CREATED + DAY + number)
    sync(*configured)

    pages, discussions = count_requests(fake_moodle, configured)

    assert discussions == 0
    assert pages <= number_of_questions // 10 + 1


def test_only_the_answered_question_is_asked_for_while_moodle_hides_the_answers(fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 5)
    for number in range(2, 6):
        forum.add_answer(number, 100 + number, now - DAY)
    answer_question(forum, now)
    sync(*configured)

    assert count_requests(fake_moodle, configured) == (1, 1)


def test_answers_that_stay_hidden_are_not_asked_for_for_ever(fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 2)
    answer_question(forum, now - 8 * DAY)
    sync(*configured)

    assert count_requests(fake_moodle, configured) == (1, 0)


def test_edited_question_arrives_although_its_answers_are_hidden(workdir, fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 2)
    forum.add_answer(1, OTHER, now - DAY)
    sync(*configured)
    list_discussions, read = fake_moodle.ws[LISTING], fake_moodle.ws[READING]
    fake_moodle.ws[LISTING] = lambda form: {
        'discussions': [{**item, 'modified': now} for item in list_discussions(form)['discussions']]
    }
    fake_moodle.ws[READING] = lambda form: {
        'posts': [{**post, 'message': 'better question'} for post in read(form)['posts']]
    }

    sync(*configured)

    assert any('better question' in path.read_text('utf-8') for path in workdir.rglob('*[[]1[]]*.md'))


def test_answers_arrive_after_the_teacher_changed_the_type_of_the_forum(workdir, fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 2)
    forum.add_answer(1, OTHER, now - DAY)
    sync(*configured)

    forum.type = 'general'
    sync(*configured)

    assert has_answer(workdir)
    # Answers of others are the latest posts now, and all of them are saved.
    assert count_requests(fake_moodle, configured) == (1, 0)


def test_answer_that_only_a_preview_saw_still_arrives(workdir, fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 1)
    answer_question(forum, now - 100)
    sync(*configured)
    for number in range(2, 27):
        forum.add_discussion(number, now - 50 + number)
    sync(*configured)
    forum.answers_are_visible_in.add(1)

    preview(configured)
    sync(*configured)

    assert has_answer(workdir)
    assert count_requests(fake_moodle, configured) == (1, 0)


def test_own_answer_that_is_written_while_the_sync_reads_does_not_end_the_search(workdir, fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 1)
    forum.add_answer(1, OTHER, now - DAY)
    read = fake_moodle.ws[READING]

    def answer_before_reading(form):
        if not forum.own_answers:
            forum.add_own_answer(1, OWN, now)
        return read(form)

    fake_moodle.ws[READING] = answer_before_reading
    sync(*configured)

    forum.answers_are_visible_in.add(1)
    sync(*configured)

    assert has_answer(workdir)


def shorten_notes(configured):
    "Like the versions that do not know hidden answers write them"
    store = AnswerStore(StateRecorder(*configured).db_file, configured[0].get_moodle_URL().url_base, STUDENT_ID)
    note = store.load(601, 'known_discussions').answer
    store.save(601, 'known_discussions', {key: entry[:2] for key, entry in note.items()}, 0, True)


@pytest.fixture(params=[forget_notes, shorten_notes])
def old_archive(request, fake_moodle, configured, now):
    "The oldest of 25 questions has a missing answer, which is visible now."
    forum = QuestionForum(fake_moodle, 25)
    answer_question(forum, now - 30 * DAY)
    for number in range(2, 26):
        forum.modified[number] = forum.written[number] = now - 100 - number
    sync(*configured)
    request.param(configured)
    forum.answers_are_visible_in.add(1)
    return forum


def test_normal_sync_does_not_search_an_old_archive_for_missing_answers(workdir, fake_moodle, configured, old_archive):
    assert count_requests(fake_moodle, configured) == (1, 0)
    assert not has_answer(workdir)


def test_first_sync_after_the_update_asks_for_no_more_than_an_older_version(fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 25)
    sync(*configured)
    for number in forum.subjects:
        forum.add_answer(number, 100 + number, now + number)
    forget_notes(configured)

    # An older version asks for this in each sync, because the hidden answers are newer than all saved posts.
    assert count_requests(fake_moodle, configured) == (3, 25)
    assert count_requests(fake_moodle, configured) == (3, 0)


def test_full_sync_finds_the_missing_answers_of_an_old_archive(workdir, fake_moodle, configured, old_archive):
    full_sync(*configured)

    assert has_answer(workdir)
    assert count_requests(fake_moodle, configured) == (1, 0)


def test_full_sync_notes_the_discussions_that_still_hide_answers(workdir, fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 2)
    answer_question(forum, now - 100)
    sync(*configured)
    forget_notes(configured)

    full_sync(*configured)
    forum.answers_are_visible_in.add(1)
    sync(*configured)

    assert has_answer(workdir)


def test_deleted_discussion_is_not_searched_for_ever(fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 25)
    answer_question(forum, now - 100)
    sync(*configured)
    del forum.subjects[1]
    forum.add_discussion(26, now - 50)

    assert count_requests(fake_moodle, configured) == (3, 1)
    assert count_requests(fake_moodle, configured) == (1, 0)


@pytest.fixture
def forum_with_deep_answer(fake_moodle, now):
    "The student has answered the last of 45 questions, so it is on the fifth page."
    forum = QuestionForum(fake_moodle, 45)
    for number in range(2, 46):
        forum.modified[number] = forum.written[number] = now - 1000 - number
    answer_question(forum, now - 5000)
    return forum


def refuse_pages_from(monkeypatch, first_page, error):
    fetch = ForumMod._fetch_page_of_discussions

    async def refuse(self, forum, page_num, *args):
        if page_num >= first_page:
            raise error
        return await fetch(self, forum, page_num, *args)

    monkeypatch.setattr(ForumMod, '_fetch_page_of_discussions', refuse)


@pytest.mark.parametrize(
    'error',
    [RequestRejectedError('x'), MalformedAnswerError('x'), ConnectionError('x')],
    ids=lambda err: type(err).__name__,
)
def test_refused_page_costs_only_the_search_for_hidden_answers(
    workdir, fake_moodle, configured, now, monkeypatch, forum_with_deep_answer, error
):
    forum = forum_with_deep_answer
    sync(*configured)
    forum.answers_are_visible_in.add(1)
    forum.add_discussion(46, now - 20)

    with monkeypatch.context() as patch:
        refuse_pages_from(patch, 3, error)
        sync(*configured)
    assert '46.pdf' in names(workdir)
    assert not has_answer(workdir)

    sync(*configured)
    assert has_answer(workdir)
    assert count_requests(fake_moodle, configured) == (1, 0)


def test_page_that_is_refused_for_good_is_not_asked_for_for_ever(
    fake_moodle, configured, monkeypatch, forum_with_deep_answer
):
    sync(*configured)
    refuse_pages_from(monkeypatch, 3, RequestRejectedError('x'))

    pages = [count_requests(fake_moodle, configured)[0] for _ in range(2)]
    end_wait(monkeypatch)
    pages += [count_requests(fake_moodle, configured)[0] for _ in range(2)]

    assert pages == [3, 3, 3, 1]


def test_refused_page_above_the_known_discussions_costs_no_post(
    workdir, fake_moodle, configured, now, monkeypatch, caplog, forum_with_deep_answer
):
    sync(*configured)
    before = names(workdir)
    for number in range(46, 60):
        forum_with_deep_answer.add_discussion(number, now - 100 + number)

    with monkeypatch.context() as patch:
        refuse_pages_from(patch, 1, RequestRejectedError('refused'))
        sync(*configured)
    after_the_refusal = names(workdir)
    sync(*configured)

    assert after_the_refusal == before
    assert "The forum 'Questions' is left for the next run: refused" in caplog.text
    assert {f'{number}.pdf' for number in range(46, 60)} <= set(names(workdir))


def refuse_discussion(site, number):
    "@return: A function that ends it"
    read = site.ws[READING]
    site.ws[READING] = lambda form: moodle_error('x', 'x') if form['discussionid'] == str(number) else read(form)
    return lambda: site.ws.update({READING: read})


@pytest.mark.parametrize('refused', ['page', 'discussion'])
def test_one_failure_after_the_type_of_the_forum_changed_costs_no_old_answer(
    workdir, fake_moodle, configured, now, monkeypatch, refused
):
    forum = QuestionForum(fake_moodle, 45)
    forum.add_answer(1, OTHER, CREATED)
    sync(*configured)
    forum.type = 'general'

    with monkeypatch.context() as patch:
        if refused == 'page':
            refuse_pages_from(patch, 3, ConnectionError('x'))
        else:
            patch.setitem(fake_moodle.ws, READING, moodle_error('x', 'x'))
        sync(*configured)
    assert not has_answer(workdir)
    sync(*configured)

    assert has_answer(workdir)
    assert count_requests(fake_moodle, configured) == (1, 0)


def test_note_that_can_not_be_loaded_once_is_not_replaced(workdir, fake_moodle, configured, now, monkeypatch):
    forum = QuestionForum(fake_moodle, 3)
    answer_question(forum, now - 100)
    sync(*configured)
    forum.add_discussion(4, now - 50)

    def refuse(*_args):
        raise sqlite3.OperationalError('database is locked')

    with monkeypatch.context() as patch:
        patch.setattr(AnswerStore, 'load', refuse)
        sync(*configured)
    forum.answers_are_visible_in.add(1)
    sync(*configured)

    assert '4.pdf' in names(workdir)
    assert has_answer(workdir)


def test_waiting_discussion_that_is_refused_for_good_is_asked_for_once_a_day(fake_moodle, configured, now, wait):
    forum = QuestionForum(fake_moodle, 3)
    answer_question(forum, now - 100)
    sync(*configured)
    refuse_discussion(fake_moodle, 1)
    sync(*configured)

    in_the_first_week = count_requests(fake_moodle, configured)
    wait(8 * DAY)
    later = [count_requests(fake_moodle, configured) for _ in range(2)]

    # An unknown error is a doubt about the whole Moodle, so the list is asked for once more.
    assert in_the_first_week == (2, 1)
    assert later == [(2, 1), (1, 0)]


def test_full_sync_that_can_not_read_a_waiting_discussion_does_not_forget_it(workdir, fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 3)
    answer_question(forum, now - 100)
    sync(*configured)

    stop_refusing = refuse_discussion(fake_moodle, 1)
    full_sync(*configured)
    stop_refusing()
    forum.answers_are_visible_in.add(1)
    sync(*configured)

    assert has_answer(workdir)


def test_note_that_is_not_saved_once_costs_no_answer(workdir, fake_moodle, configured, now, monkeypatch):
    forum = QuestionForum(fake_moodle, 3)
    forum.add_answer(1, OTHER, now - DAY)
    sync(*configured)
    forum.add_own_answer(1, OWN, now - 100)

    def refuse(*_args):
        raise sqlite3.OperationalError('database is locked')

    with monkeypatch.context() as patch:
        patch.setattr(AnswerStore, 'save', refuse)
        sync(*configured)
    sync(*configured)
    forum.answers_are_visible_in.add(1)
    sync(*configured)

    assert has_answer(workdir)


def test_discussion_that_fails_while_it_is_waited_for_is_tried_again(workdir, fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 2)
    answer_question(forum, now)
    sync(*configured)
    forum.answers_are_visible_in.add(1)
    read = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda _form: moodle_error('x', 'x')
    sync(*configured)

    fake_moodle.ws[READING] = read
    sync(*configured)

    assert has_answer(workdir)


@pytest.mark.parametrize(
    'note',
    [
        '[]',
        '{"x": [1, [1], "none"], "1": [1, [1], "x"], "2": [1, [1], ["none"], 7]}',
        'broken',
    ],
)
def test_damaged_note_does_not_stop_the_sync(fake_moodle, configured, now, note):
    forum = QuestionForum(fake_moodle, 2)
    answer_question(forum, now)
    sync(*configured)
    execute(configured, f"UPDATE remembered_answers SET answer = '{note}' WHERE request = 'known_discussions'")

    failed = sync(*configured)

    assert failed == []


@pytest.mark.parametrize('replies', [None, 'x', -1, [], 2**70, float('nan')])
def test_damaged_number_of_replies_costs_no_post(workdir, fake_moodle, configured, now, replies):
    forum = QuestionForum(fake_moodle, 2)
    answer_question(forum, now)
    forum.answers_are_visible_in.add(1)
    list_discussions = fake_moodle.ws[LISTING]
    fake_moodle.ws[LISTING] = lambda form: {
        'discussions': [{**item, 'numreplies': replies} for item in list_discussions(form)['discussions']]
    }

    sync(*configured)

    assert has_answer(workdir)


def save_placeholder(configured, workdir, forum, post_id=OTHER):
    "What versions before 2.3.12 did: the placeholder is an entry like a post, without a time."
    database = StateRecorder(*configured)
    question = next(
        entry
        for entry in changed_files(database.get_stored_files())
        if entry.content_filename.startswith('[1] ') and entry.content_type == 'description'
    )
    question.content_filename = f'[{post_id}] Author (hidden) response to [1]'
    question.content_timemodified = 0
    question.content_fileurl = ''
    question.hash = 'x'
    path = Path(question.saved_to).with_name(f'{question.content_filename}.md')
    path.write_text('This post is currently hidden')
    question.saved_to = str(path)
    database.new_file(question, 101, 'Linear Algebra')
    execute(configured, 'UPDATE files SET notified = 1')
    return path


def make_archive_with_placeholder(fake_moodle, configured, workdir, now):
    forum = QuestionForum(fake_moodle, 2, sends_placeholders=True)
    answer_question(forum, now)
    sync(*configured)
    path = save_placeholder(configured, workdir, forum)
    return forum, path


def assert_placeholder_is_an_old_version(configured, path):
    assert not path.exists()
    old_path = path.with_name(f'{path.stem}_old.md')
    assert old_path.read_text() == 'This post is currently hidden'
    config, opts = configured
    assert [file.saved_to for file in changed_files(load_old_files(Session(opts, config)))] == [str(old_path)]
    assert not any('hidden' in name for name in current_texts(configured))


@pytest.mark.parametrize('run', [sync, full_sync])
def test_saved_placeholder_becomes_an_old_version_when_the_answer_arrives(workdir, fake_moodle, configured, now, run):
    forum, path = make_archive_with_placeholder(fake_moodle, configured, workdir, now)
    sync(*configured)
    assert path.exists()
    if run is full_sync:
        forget_notes(configured)

    forum.answers_are_visible_in.add(1)
    run(*configured)

    assert has_answer(workdir)
    assert_placeholder_is_an_old_version(configured, path)
    assert count_requests(fake_moodle, configured) == (1, 0)


def test_message_names_the_answer_as_new_and_not_as_a_change(workdir, fake_moodle, configured, now, monkeypatch):
    forum, _path = make_archive_with_placeholder(fake_moodle, configured, workdir, now)
    forum.answers_are_visible_in.add(1)
    monkeypatch.setattr(StateRecorder, 'notified', lambda *_args: None)

    sync(*configured)

    news = changed_files(StateRecorder(*configured).changes_to_notify())
    texts = [file for file in news if file.content_type == 'description']
    assert [(file.content_filename, bool(file.modified)) for file in texts] == [
        (f'[{OTHER}] Robin response to [1]', False)
    ]


def test_placeholder_beside_a_saved_answer_becomes_an_old_version(workdir, fake_moodle, configured, now):
    forum, path = make_archive_with_placeholder(fake_moodle, configured, workdir, now)
    forum.answers_are_visible_in.add(1)
    config, opts = configured
    sync(config, replace(opts, without_downloading_files=True))
    assert path.exists()

    sync(*configured)

    assert_placeholder_is_an_old_version(configured, path)


def test_placeholder_of_a_post_that_was_deleted_later_stays(workdir, fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 2, sends_placeholders=True)
    answer_question(forum, now)
    forum.answers_are_visible_in.add(1)
    sync(*configured)
    path = save_placeholder(configured, workdir, forum)
    read = fake_moodle.ws[READING]
    fake_moodle.ws[READING] = lambda form: {
        'posts': [
            make_placeholder(post, is_deleted=True) if post['id'] == OTHER else post for post in read(form)['posts']
        ]
    }

    sync(*configured)
    full_sync(*configured)

    assert path.exists()
    assert has_answer(workdir)
    assert count_requests(fake_moodle, configured) == (1, 0)


def test_placeholder_that_can_not_be_renamed_is_tried_again(workdir, fake_moodle, configured, now, monkeypatch, caplog):
    forum, path = make_archive_with_placeholder(fake_moodle, configured, workdir, now)
    forum.answers_are_visible_in.add(1)

    def refuse(*_args):
        raise PermissionError('in use')

    with monkeypatch.context() as patch:
        patch.setattr('moodle_dl.moodle.saved_placeholders.os.rename', refuse)
        replace_saved_placeholders(StateRecorder(*configured))
        config, opts = configured
        sync(config, replace(opts, without_downloading_files=True))
        replace_saved_placeholders(StateRecorder(*configured))
    assert path.exists()
    assert 'left for the next run' in caplog.text

    replace_saved_placeholders(StateRecorder(*configured))

    assert_placeholder_is_an_old_version(configured, path)


def test_placeholder_keeps_its_name_if_the_database_refuses_the_change(
    workdir, fake_moodle, configured, now, monkeypatch
):
    forum, path = make_archive_with_placeholder(fake_moodle, configured, workdir, now)
    forum.answers_are_visible_in.add(1)

    def refuse(*_args):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(StateRecorder, 'store_as_old_version', refuse)

    failed = sync(*configured)

    assert failed == []
    assert path.exists()
    assert not list(workdir.rglob('*_old*'))


def test_run_goes_on_if_a_placeholder_can_not_get_its_name_back(
    workdir, fake_moodle, configured, now, monkeypatch, caplog
):
    forum, path = make_archive_with_placeholder(fake_moodle, configured, workdir, now)
    forum.answers_are_visible_in.add(1)
    rename = os.rename

    def refuse(*_args):
        raise sqlite3.OperationalError('database is locked')

    def rename_only_from_placeholder(source, target):
        if source != str(path):
            raise PermissionError('in use')
        rename(source, target)

    monkeypatch.setattr(StateRecorder, 'store_as_old_version', refuse)
    monkeypatch.setattr('moodle_dl.moodle.saved_placeholders.os.rename', rename_only_from_placeholder)

    failed = sync(*configured)

    assert failed == []
    assert 'keeps the name' in caplog.text


def test_texts_of_forums_are_not_loaded_to_find_no_placeholder(fake_moodle, configured, monkeypatch):
    QuestionForum(fake_moodle, 2)
    sync(*configured)

    monkeypatch.delattr(StateRecorder, 'get_all_saved_texts_of_forums')

    replace_saved_placeholders(StateRecorder(*configured))
