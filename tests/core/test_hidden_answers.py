"""Answers in question and answer forums arrive when Moodle shows them, and waiting for them costs few requests."""

import asyncio
import sqlite3
import time
from dataclasses import replace
from pathlib import Path

import pytest

from moodle_dl.core.archive import load_old_files
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import sync as run_sync
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.saved_placeholders import replace_saved_placeholders
from tests.conftest import changed_files, load_configured
from tests.fake_forum import CREATED, names
from tests.fake_moodle import moodle_error
from tests.fake_question_forum import READING, QuestionForum, make_placeholder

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


@pytest.mark.parametrize('run', [sync, full_sync])
def test_answers_that_an_older_version_never_got_arrive_once(workdir, fake_moodle, configured, now, run):
    forum = QuestionForum(fake_moodle, 25)
    answer_question(forum, now - 30 * DAY)
    for number in range(2, 26):
        forum.modified[number] = now - number
        forum.written[number] = now - number
    sync(*configured)
    forget_notes(configured)
    forum.answers_are_visible_in.add(1)

    run(*configured)

    assert has_answer(workdir)
    assert count_requests(fake_moodle, configured) == (1, 0)


def test_deleted_discussion_is_not_searched_for_ever(fake_moodle, configured, now):
    forum = QuestionForum(fake_moodle, 25)
    answer_question(forum, now)
    sync(*configured)
    del forum.subjects[1]
    forum.add_discussion(26, now + 1)

    assert count_requests(fake_moodle, configured) == (3, 1)
    assert count_requests(fake_moodle, configured) == (1, 0)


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
    'note', ['[]', '{"discussions": 5}', '{"discussions": {"x": "visible soon", "1": 7, "2": ["x"]}}', 'broken']
)
def test_damaged_note_does_not_stop_the_sync(fake_moodle, configured, now, note):
    forum = QuestionForum(fake_moodle, 2)
    answer_question(forum, now)
    sync(*configured)
    execute(configured, f"UPDATE remembered_answers SET answer = '{note}' WHERE request = 'hidden_answers'")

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
    forget_notes(configured)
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

    forum.answers_are_visible_in.add(1)
    run(*configured)

    assert has_answer(workdir)
    assert_placeholder_is_an_old_version(configured, path)
    assert count_requests(fake_moodle, configured) == (1, 0)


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
