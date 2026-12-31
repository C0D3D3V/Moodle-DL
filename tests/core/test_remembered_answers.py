"""Submissions and lessons are read through functions that log a view, so only again after a change."""

import asyncio
import logging
import sqlite3
import threading
import time

import pytest

from moodle_dl.answer_store import AnswerStore
from moodle_dl.core.run_control import RunControl, RunStoppedError
from moodle_dl.core.session import Session
from moodle_dl.core.sync import plan_sync
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.mods.assign import AssignMod
from moodle_dl.moodle.mods.lesson import LessonMod
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestHelper
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import TOKEN, moodle_error, section
from tests.waiting import LIMIT_SECONDS, wait_until_async

ASSIGNMENT, LESSON = 501, 502
SUBMISSION_STATUS = 'mod_assign_get_submission_status'
PAGE_DATA = 'mod_lesson_get_page_data'
USER_ATTEMPT = 'mod_lesson_get_user_attempt'
GRADED_AT = 1_700_000_000


def essay_plugins(site):
    essay = {'filename': 'essay.pdf', 'filepath': '/', 'filesize': 5, 'timemodified': 1_600_000_000}
    essay['fileurl'] = site.add_file('60/assignsubmission_file/submission_files/1/essay.pdf', b'essay')
    return [{'type': 'file', 'fileareas': [{'area': 'submission_files', 'files': [essay]}]}]


def submission_status(site, grade=None, **last_attempt):
    plugins = essay_plugins(site)
    status = {'lastattempt': {'submission': {'plugins': plugins}, 'gradingstatus': 'notgraded', **last_attempt}}
    if grade is not None:
        status['lastattempt']['gradingstatus'] = 'graded'
        status['feedback'] = {'gradefordisplay': grade, 'gradeddate': GRADED_AT, 'plugins': []}
    return status


@pytest.fixture
def site(fake_moodle):
    "A course with an assignment and a lesson with two pages, as Moodle 4.5 answers."
    modules = [
        {'id': ASSIGNMENT, 'name': 'Essay', 'modname': 'assign'},
        {'id': LESSON, 'name': 'Vectors', 'modname': 'lesson'},
    ]
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', modules)])
    fake_moodle.ws['mod_assign_get_assignments'] = {
        'courses': [{'id': 101, 'assignments': [{'id': 3, 'cmid': ASSIGNMENT, 'name': 'Essay', 'intro': ''}]}]
    }
    fake_moodle.ws['mod_assign_get_submissions'] = {'assignments': []}
    fake_moodle.ws['mod_lesson_get_lessons_by_courses'] = {
        'lessons': [{'id': 4, 'course': 101, 'coursemodule': LESSON, 'name': 'Vectors', 'intro': ''}]
    }
    fake_moodle.ws[SUBMISSION_STATUS] = submission_status(fake_moodle, grade='80 / 100')
    set_lesson(fake_moodle, {1: 'First page', 2: 'Second page'})
    return fake_moodle


def set_reached_pages(site, *attempts, answered=()):
    "@param attempts: For each attempt the content pages and the page behind each of them"
    site.ws['mod_lesson_get_lesson_access_information'] = {'attemptscount': max(len(attempts) - 1, 0)}
    site.ws['mod_lesson_get_content_pages_viewed'] = lambda form: {
        'pages': [
            {'pageid': page_id, 'nextpageid': next_page_id}
            for page_id, next_page_id in dict(enumerate(attempts)).get(int(form['lessonattempt']), {}).items()
        ]
    }
    site.ws['mod_lesson_get_questions_attempts'] = {'attempts': [{'pageid': page_id} for page_id in answered]}


def set_lesson(site, pages, modified_at=GRADED_AT, earned=5):
    set_reached_pages(site, {}, answered=pages)
    site.ws[USER_ATTEMPT] = {
        'answerpages': [
            {'page': {'id': page_id, 'lessonid': 4, 'qtype': 20, 'timemodified': modified_at}} for page_id in pages
        ],
        'userstats': {'completed': GRADED_AT, 'gradeinfo': {'earned': earned, 'total': 10}},
    }
    site.ws[PAGE_DATA] = lambda form: {
        'page': {'id': int(form['pageid']), 'lessonid': 4, 'timemodified': modified_at},
        'contentfiles': [],
        'pagecontent': pages[int(form['pageid'])],
    }


@pytest.fixture
def config_and_opts(workdir, site):
    return load_configured(workdir, site, download_submissions=True, download_lessons=True, download_descriptions=True)


def calls_that_log_a_view(site):
    return [call['wsfunction'] for call in site.calls if call['wsfunction'] in (SUBMISSION_STATUS, PAGE_DATA)]


def text_of(workdir, name):
    [path] = [path for path in workdir.rglob(name) if '_old' not in path.name]
    return path.read_text(encoding='utf-8')


def test_second_sync_without_changes_does_not_read_submissions_and_lessons_again(config_and_opts, site):
    first_changes, _ = sync(*config_and_opts)
    first_calls = calls_that_log_a_view(site)
    site.calls.clear()

    second_changes, _ = sync(*config_and_opts)

    assert sorted(first_calls) == [SUBMISSION_STATUS, PAGE_DATA, PAGE_DATA]
    assert {file.content_filename for file in changed_files(first_changes)} == {'essay.pdf', 'grade', 'Vectors'}
    assert calls_that_log_a_view(site) == []
    assert changed_files(second_changes) == []


def test_new_grade_and_feedback_arrive_on_the_next_sync(config_and_opts, site, workdir):
    site.ws[SUBMISSION_STATUS] = submission_status(site)
    sync(*config_and_opts)
    graded = submission_status(site, grade='95 / 100')
    graded['feedback']['plugins'] = [{'editorfields': [{'description': 'Feedback comments', 'text': 'Well done'}]}]
    site.ws[SUBMISSION_STATUS] = graded
    site.report_change(ASSIGNMENT, 'grades')
    site.calls.clear()

    sync(*config_and_opts)

    assert calls_that_log_a_view(site) == [SUBMISSION_STATUS]
    assert '95 / 100' in ''.join(path.read_text() for path in workdir.rglob('grade*.md'))
    assert 'Well done' in text_of(workdir, 'Feedback comments.md')


def test_changed_lesson_page_arrives_on_the_next_sync(config_and_opts, site, workdir):
    sync(*config_and_opts)
    set_lesson(site, {1: 'First page', 2: 'Corrected page'}, modified_at=GRADED_AT + 100)
    site.report_change(LESSON, 'pages')
    site.calls.clear()

    sync(*config_and_opts)

    assert calls_that_log_a_view(site) == [PAGE_DATA, PAGE_DATA]
    assert 'Corrected page' in text_of(workdir, 'Vectors.html')


def test_new_page_and_later_grade_of_a_lesson_arrive_without_reading_the_known_pages(config_and_opts, site, workdir):
    sync(*config_and_opts)
    set_lesson(site, {1: 'First page', 2: 'Second page', 3: 'Third page'}, modified_at=GRADED_AT + 100, earned=9)
    site.report_change(LESSON, 'pagesviewed')
    site.calls.clear()

    sync(*config_and_opts)

    assert [call['pageid'] for call in site.calls_of(PAGE_DATA)] == ['3']
    lesson = text_of(workdir, 'Vectors.html')
    assert all(page in lesson for page in ('First page', 'Second page', 'Third page'))
    assert any('9 / 10' in path.read_text() for path in workdir.rglob('grade*.md'))


def test_completion_of_an_activity_does_not_count_as_a_change(config_and_opts, site):
    sync(*config_and_opts)
    site.report_change(ASSIGNMENT, 'completion')
    site.report_change(LESSON, 'completion')
    site.calls.clear()

    sync(*config_and_opts)

    assert calls_that_log_a_view(site) == []


def test_hidden_grade_arrives_when_the_teacher_shows_it(config_and_opts, site, workdir):
    site.ws[SUBMISSION_STATUS] = submission_status(site, gradingstatus='graded')
    sync(*config_and_opts)
    site.ws[SUBMISSION_STATUS] = submission_status(site, grade='70 / 100')

    sync(*config_and_opts)
    site.calls.clear()
    sync(*config_and_opts)

    assert any('70 / 100' in path.read_text() for path in workdir.rglob('grade*.md'))
    assert calls_that_log_a_view(site) == []


def test_first_submission_of_the_group_by_another_member_arrives(config_and_opts, site, workdir):
    [assignment] = site.ws['mod_assign_get_assignments']['courses'][0]['assignments']
    assignment['teamsubmission'] = 1
    # Moodle leaves out teamsubmission until somebody hands in
    site.ws[SUBMISSION_STATUS] = {'lastattempt': {'submissiongroup': 7, 'gradingstatus': 'notgraded'}}
    sync(*config_and_opts)
    site.ws[SUBMISSION_STATUS] = {
        'lastattempt': {
            'submissiongroup': 7,
            'gradingstatus': 'notgraded',
            'teamsubmission': {'plugins': essay_plugins(site)},
        }
    }

    sync(*config_and_opts)

    assert [found.read_bytes() for found in workdir.rglob('essay.pdf')] == [b'essay']


def test_file_whose_download_failed_is_fetched_later_without_another_view(config_and_opts, site, workdir):
    path, content = next(iter(site.files.items()))
    site.files.clear()
    _, failed = sync(*config_and_opts)
    site.files[path] = content
    site.calls.clear()

    sync(*config_and_opts)

    assert [task.file.content_filename for task in failed] == ['essay.pdf']
    assert [found.read_bytes() for found in workdir.rglob('essay.pdf')] == [b'essay']
    assert calls_that_log_a_view(site) == []


def test_changes_found_by_a_sync_that_stopped_before_the_downloads_are_not_lost(config_and_opts, site, workdir):
    config, opts = config_and_opts
    sync(config, opts)
    site.ws[SUBMISSION_STATUS] = submission_status(site, grade='95 / 100')
    site.report_change(ASSIGNMENT, 'gradeitems')
    asyncio.run(MoodleService(config, opts).fetch_state(StateRecorder(config, opts)))

    sync(config, opts)

    assert any('95 / 100' in path.read_text() for path in workdir.rglob('grade*.md'))


def test_rejected_call_keeps_the_known_files_and_is_repeated(config_and_opts, site, workdir):
    sync(*config_and_opts)
    site.report_change(ASSIGNMENT, 'grades')
    site.report_change(LESSON, 'pages')
    page_data = site.ws[PAGE_DATA]
    site.ws[SUBMISSION_STATUS] = site.ws[PAGE_DATA] = moodle_error('dmlreadexception', 'Error reading from database')
    rejected_changes, _ = sync(*config_and_opts)
    site.changes.clear()
    site.ws[SUBMISSION_STATUS] = submission_status(site, grade='95 / 100')
    site.ws[PAGE_DATA] = page_data
    site.calls.clear()

    sync(*config_and_opts)

    assert changed_files(rejected_changes) == []
    assert sorted(calls_that_log_a_view(site)) == [SUBMISSION_STATUS, PAGE_DATA, PAGE_DATA]
    assert any('95 / 100' in path.read_text() for path in workdir.rglob('grade*.md'))


@pytest.mark.parametrize('was_read_before', [True, False])
def test_page_that_moodle_refuses_for_a_while_arrives_later(config_and_opts, site, workdir, was_read_before):
    if was_read_before:
        sync(*config_and_opts)
        site.report_change(LESSON, 'pages')
    set_lesson(site, {1: 'New first page', 2: 'New second page'}, modified_at=GRADED_AT + 100)
    page_data = site.ws[PAGE_DATA]
    site.ws[PAGE_DATA] = lambda form: (
        moodle_error('lessonclosed', 'This lesson closed') if form['pageid'] == '2' else page_data(form)
    )
    sync(*config_and_opts)
    changes_while_refused, _ = sync(*config_and_opts)
    site.ws[PAGE_DATA] = page_data

    sync(*config_and_opts)

    assert changed_files(changes_while_refused) == []
    assert 'New second page' in text_of(workdir, 'Vectors.html')


def test_changed_lesson_that_moodle_refuses_is_reported_only_when_its_pages_arrive(
    config_and_opts, site, workdir, caplog
):
    sync(*config_and_opts)
    site.report_change(LESSON, 'pages')
    set_lesson(site, {1: 'New first page', 2: 'New second page'}, modified_at=GRADED_AT + 100)
    page_data = site.ws[PAGE_DATA]
    site.ws[PAGE_DATA] = moodle_error('lessonclosed', 'This lesson closed')

    with caplog.at_level(logging.INFO):
        changes_while_refused, _ = sync(*config_and_opts)
    site.ws[PAGE_DATA] = page_data
    sync(*config_and_opts)

    assert changed_files(changes_while_refused) == []
    assert 'so the last known one is kept: Vectors' in caplog.text
    assert 'New first page' in text_of(workdir, 'Vectors.html')
    assert len(list(workdir.rglob('Vectors*.html'))) == 2


def forget_answers(config, opts):
    with sqlite3.connect(StateRecorder(config, opts).db_file) as conn:
        conn.execute('DROP TABLE remembered_answers')


@pytest.mark.parametrize('function', [SUBMISSION_STATUS, USER_ATTEMPT, PAGE_DATA])
@pytest.mark.parametrize('are_answers_known', [True, False])
def test_files_of_an_activity_that_can_not_be_read_are_not_deleted(
    config_and_opts, site, workdir, function, are_answers_known
):
    sync(*config_and_opts)
    files_on_disk = sorted(workdir.rglob('*.*'))
    if not are_answers_known:
        forget_answers(*config_and_opts)
    answer = site.ws[function]
    site.ws[function] = moodle_error('dmlreadexception', 'Error reading from database')

    changes, _ = sync(*config_and_opts)
    site.ws[function] = answer
    later_changes, _ = sync(*config_and_opts)

    assert changed_files(changes) == []
    assert changed_files(later_changes) == []
    assert sorted(workdir.rglob('*.*')) == files_on_disk


def test_lesson_that_was_never_started_is_not_incomplete(config_and_opts, site):
    site.ws[PAGE_DATA] = moodle_error('cannotfindtimer', 'Error: could not find lesson_timer records')
    [lesson] = site.ws['mod_lesson_get_lessons_by_courses']['lessons']
    lesson['intro'] = 'Read this first'
    sync(*config_and_opts)
    lesson['intro'] = ''

    changes, _ = sync(*config_and_opts)

    assert [(file.content_filename, file.deleted) for file in changed_files(changes)] == [('Lesson intro', True)]


def test_incomplete_lesson_does_not_replace_the_complete_one(config_and_opts, site, workdir):
    sync(*config_and_opts)
    forget_answers(*config_and_opts)
    page_data = site.ws[PAGE_DATA]
    site.ws[PAGE_DATA] = lambda form: moodle_error('x', 'x') if form['pageid'] == '2' else page_data(form)

    changes, _ = sync(*config_and_opts)

    assert changed_files(changes) == []
    assert 'Second page' in text_of(workdir, 'Vectors.html')


def test_group_files_stay_if_the_list_of_members_can_not_be_read(config_and_opts, site, workdir):
    submission = {'userid': 9, 'groupid': 0, 'plugins': essay_plugins(site)}
    site.ws['mod_assign_get_submissions'] = lambda _form: {
        'assignments': [{'assignmentid': 3, 'submissions': [submission]}]
    }
    site.ws['core_enrol_get_enrolled_users'] = [{'id': 9, 'fullname': 'Other Student'}]
    sync(*config_and_opts)
    site.ws['core_enrol_get_enrolled_users'] = moodle_error('nopermissions', 'No permission')

    changes, _ = sync(*config_and_opts)

    assert len(list(workdir.rglob('essay.pdf'))) == 2
    assert changed_files(changes) == []


def test_one_rejected_submission_does_not_stop_the_sync(config_and_opts, site):
    site.ws[SUBMISSION_STATUS] = moodle_error('nopermission', 'No permission')

    changes, failed = sync(*config_and_opts)

    assert 'Vectors' in {file.content_filename for file in changed_files(changes)}
    assert failed == []


@pytest.mark.parametrize(
    'answer',
    [
        moodle_error('accessexception', 'Access control exception'),
        {'instances': None},
        {'instances': [None, {'id': ASSIGNMENT, 'updates': [None, {'name': None}]}], 'warnings': None},
        {'instances': [], 'warnings': [{'item': 'module', 'itemid': ASSIGNMENT, 'warningcode': 'missingcallback'}]},
        [],
    ],
)
def test_activities_are_not_read_again_if_moodle_can_not_say_whether_they_changed(config_and_opts, site, answer):
    sync(*config_and_opts)
    site.ws['core_course_check_updates'] = answer
    site.calls.clear()

    changes, _ = sync(*config_and_opts)

    assert calls_that_log_a_view(site) == []
    assert changed_files(changes) == []


def test_moodle_without_the_check_for_updates_is_not_asked_for_it(config_and_opts, site, caplog):
    site.site_version = '2016052300'
    sync(*config_and_opts)
    site.calls.clear()

    with caplog.at_level(logging.INFO):
        sync(*config_and_opts)

    assert calls_that_log_a_view(site) == []
    assert site.calls_of('core_course_check_updates') == []
    assert f'does not say whether these activities of course 101 changed: {ASSIGNMENT}.' in caplog.text


def test_many_activities_are_checked_in_several_requests(config_and_opts, site):
    module_ids = range(1000, 1250)
    assignments = [{'id': cmid, 'cmid': cmid, 'name': f'Essay {cmid}', 'intro': ''} for cmid in module_ids]
    site.ws['mod_assign_get_assignments'] = {'courses': [{'id': 101, 'assignments': assignments}]}
    sync(*config_and_opts)
    site.report_change(1249, 'grades')
    site.calls.clear()

    sync(*config_and_opts)

    assert len(site.calls_of('core_course_check_updates')) == 4
    assert [call['assignid'] for call in site.calls_of(SUBMISSION_STATUS)] == ['1249']


def test_answers_of_another_account_are_not_used(config_and_opts, site):
    sync(*config_and_opts)
    site.user_id = 8
    site.calls.clear()

    sync(*config_and_opts)

    assert len(site.calls_of(SUBMISSION_STATUS)) == 1


def test_archive_of_an_older_version_is_read_once_and_nothing_is_downloaded_again(config_and_opts, site):
    config, opts = config_and_opts
    sync(config, opts)
    forget_answers(config, opts)
    site.calls.clear()

    first_changes, _ = sync(config, opts)
    calls_of_first_sync = calls_that_log_a_view(site)
    site.calls.clear()
    sync(config, opts)

    assert changed_files(first_changes) == []
    assert len(calls_of_first_sync) == 3
    assert calls_that_log_a_view(site) == []


@pytest.mark.parametrize('damaged_answer', ['{', '[]', '{"lastattempt": null}', '{"lastattempt": {}}'])
def test_damaged_answer_is_read_again(config_and_opts, site, damaged_answer):
    config, opts = config_and_opts
    sync(config, opts)
    with sqlite3.connect(StateRecorder(config, opts).db_file) as conn:
        conn.execute('UPDATE remembered_answers SET answer = ? WHERE module_id = ?', (damaged_answer, ASSIGNMENT))
    site.calls.clear()

    changes, _ = sync(config, opts)

    assert calls_that_log_a_view(site) == [SUBMISSION_STATUS]
    assert changed_files(changes) == []


@pytest.mark.parametrize('header', [None, '', 'yesterday'])
def test_unusable_time_of_the_server_is_recognised(header):
    assert RequestHelper._parse_server_time(header) is None


def test_local_clock_with_a_wide_margin_counts_without_a_time_of_the_server(config_and_opts, site, monkeypatch):
    monkeypatch.setattr(RequestHelper, '_parse_server_time', staticmethod(lambda _header: None))
    monkeypatch.setattr('moodle_dl.moodle.remembered_answers.time.time', lambda: time.time_ns() / 1e9 + 3600)
    sync(*config_and_opts)
    site.report_change(ASSIGNMENT, 'grades')
    site.calls.clear()

    sync(*config_and_opts)

    assert calls_that_log_a_view(site) == [SUBMISSION_STATUS]


def test_time_of_the_server_counts_instead_of_the_local_clock(config_and_opts, site, monkeypatch):
    monkeypatch.setattr('moodle_dl.moodle.remembered_answers.time.time', lambda: 4_000_000_000)
    sync(*config_and_opts)
    site.report_change(ASSIGNMENT, 'grades')
    site.calls.clear()

    sync(*config_and_opts)

    assert calls_that_log_a_view(site) == [SUBMISSION_STATUS]


DAMAGED_ANSWERS = {
    SUBMISSION_STATUS: {'lastattempt': {'submission': {'plugins': None}}},
    USER_ATTEMPT: {'answerpages': [None], 'userstats': {}},
    PAGE_DATA: {'page': {'id': 1}, 'contentfiles': None, 'pagecontent': 'x'},
}


@pytest.mark.parametrize('function', DAMAGED_ANSWERS)
def test_malformed_answer_is_not_remembered(config_and_opts, site, workdir, function):
    answer = site.ws[function]
    site.ws[function] = DAMAGED_ANSWERS[function]
    sync(*config_and_opts)
    site.ws[function] = answer

    sync(*config_and_opts)

    assert len(list(workdir.rglob('essay.pdf'))) == 1
    assert 'Second page' in text_of(workdir, 'Vectors.html')


def test_only_what_the_files_need_is_stored(config_and_opts, site):
    status = submission_status(site, grade='80 / 100')
    status['feedback']['grade'] = {'grader': 4711}
    status['previousattempts'] = [{'attemptnumber': 0, 'grade': {'grade': '13.37'}}]
    site.ws[SUBMISSION_STATUS] = status

    sync(*config_and_opts)

    with sqlite3.connect(StateRecorder(*config_and_opts).db_file) as conn:
        [(answer,)] = conn.execute('SELECT answer FROM remembered_answers WHERE module_id = ?', (ASSIGNMENT,))
    assert '80 / 100' in answer
    assert '4711' not in answer
    assert '13.37' not in answer


def test_answers_are_removed_when_their_activity_is_gone_for_a_year(config_and_opts, site):
    config, opts = config_and_opts
    sync(config, opts)
    db_file = StateRecorder(config, opts).db_file
    with sqlite3.connect(db_file) as conn:
        conn.execute('UPDATE remembered_answers SET last_used = last_used - 366 * 24 * 60 * 60')
    site.ws['mod_assign_get_assignments'] = {'courses': []}

    sync(config, opts)

    with sqlite3.connect(db_file) as conn:
        assert conn.execute('SELECT DISTINCT module_id FROM remembered_answers').fetchall() == [(LESSON,)]


def test_connection_error_of_the_check_does_not_stop_the_sync(config_and_opts, site, monkeypatch):
    sync(*config_and_opts)
    site.calls.clear()
    async_post = RequestHelper.async_post

    async def fail_for_the_check(self, function, *args, **kwargs):
        if function == 'core_course_check_updates':
            raise ConnectionError('Connection error: 500')
        return await async_post(self, function, *args, **kwargs)

    monkeypatch.setattr(RequestHelper, 'async_post', fail_for_the_check)

    changes, _ = sync(*config_and_opts)

    assert calls_that_log_a_view(site) == []
    assert changed_files(changes) == []


@pytest.mark.parametrize('method', ['save', 'load', 'load_times', 'mark_to_be_fetched_again', 'mark_as_used'])
def test_error_of_the_store_does_not_stop_the_sync(config_and_opts, site, monkeypatch, method):
    sync(*config_and_opts)
    site.report_change(LESSON, 'answers')
    site.calls.clear()

    def fail(*_args):
        raise sqlite3.OperationalError('disk I/O error')

    with monkeypatch.context() as patch:
        patch.setattr(AnswerStore, method, fail)
        changes, failed = sync(*config_and_opts)

    assert changed_files(changes) == []
    assert failed == []
    if method != 'save':
        assert len(calls_that_log_a_view(site)) == (2 if method == 'mark_as_used' else 0)
    site.calls.clear()
    sync(*config_and_opts)
    assert len(calls_that_log_a_view(site)) == 2


def test_without_the_options_no_table_is_created(workdir, site):
    config, opts = load_configured(workdir, site)

    sync(config, opts)

    assert not AnswerStore(StateRecorder(config, opts).db_file, '', 0).exists()


def refuse_pages(site, *page_ids):
    "@return: What answered before"
    page_data = site.ws[PAGE_DATA]

    def answer(form):
        if int(form['pageid']) in page_ids:
            return moodle_error('dmlreadexception', 'refused')
        return page_data(form) if callable(page_data) else page_data

    site.ws[PAGE_DATA] = answer
    return page_data


def test_lesson_grows_while_another_page_is_still_refused(config_and_opts, site, workdir, caplog):
    set_lesson(site, {1: 'First page', 2: 'Second page', 3: 'Third page'})
    page_data = refuse_pages(site, 2, 3)
    with caplog.at_level(logging.INFO):
        sync(*config_and_opts)
    site.ws[PAGE_DATA] = page_data
    refuse_pages(site, 3)

    sync(*config_and_opts)
    unchanged, _ = sync(*config_and_opts)

    assert 'Moodle does not show 2 of 3 pages of the lesson "Vectors"' in caplog.text
    assert 'Second page' in text_of(workdir, 'Vectors.html')
    assert changed_files(unchanged) == []


def test_corrected_page_arrives_while_a_new_page_is_refused(config_and_opts, site, workdir):
    sync(*config_and_opts)
    set_lesson(site, {1: 'Corrected page', 2: 'Second page', 3: 'Third page'}, modified_at=GRADED_AT + 100)
    site.report_change(LESSON, 'pages')
    page_data = refuse_pages(site, 3)
    sync(*config_and_opts)
    text_while_refused = text_of(workdir, 'Vectors.html')
    site.ws[PAGE_DATA] = page_data

    sync(*config_and_opts)

    assert 'Corrected page' in text_while_refused
    assert 'Third page' in text_of(workdir, 'Vectors.html')


def test_changed_cluster_that_is_refused_arrives_later(config_and_opts, site, workdir):
    def answer_with_question_of_the_cluster(text):
        site.ws[PAGE_DATA] = lambda _form: {'page': {'id': 9, 'timemodified': GRADED_AT}, 'pagecontent': text}

    answer_with_question_of_the_cluster('Old question')
    sync(*config_and_opts)
    site.ws[USER_ATTEMPT]['answerpages'][1]['page']['timemodified'] = GRADED_AT + 100
    site.report_change(LESSON, 'pages')
    site.ws[PAGE_DATA] = moodle_error('lessonclosed', 'This lesson closed')
    changes_while_refused, _ = sync(*config_and_opts)
    answer_with_question_of_the_cluster('New question')

    sync(*config_and_opts)

    assert 'Vectors' not in {file.content_filename for file in changed_files(changes_while_refused)}
    assert 'New question' in text_of(workdir, 'Vectors.html')


def file_entry(site, address, content=b'abc'):
    filename = address.rsplit('/', 1)[1]
    fileurl = site.add_file(address, content)
    return {'filename': filename, 'filepath': '/', 'filesize': len(content), 'timemodified': 5, 'fileurl': fileurl}


def test_intro_of_a_lesson_is_compared_as_usual_while_the_pages_are_refused(config_and_opts, site, workdir):
    [lesson] = site.ws['mod_lesson_get_lessons_by_courses']['lessons']
    lesson['introfiles'] = [file_entry(site, '70/mod_lesson/intro/a.pdf')]
    refuse_pages(site, 1, 2)
    sync(*config_and_opts)
    lesson['introfiles'] = [file_entry(site, '70/mod_lesson/intro/b.pdf')]
    sync(*config_and_opts)
    names_after_renaming = {path.name for path in workdir.rglob('*.pdf')}
    lesson['introfiles'] = []

    changes, _ = sync(*config_and_opts)

    assert 'b.pdf' in names_after_renaming
    assert [(file.content_filename, file.deleted) for file in changed_files(changes)] == [('b.pdf', True)]


def test_intro_that_moodle_withholds_from_a_closed_lesson_is_not_deleted(config_and_opts, site):
    [lesson] = site.ws['mod_lesson_get_lessons_by_courses']['lessons']
    lesson['intro'] = 'Read this first'
    lesson['introfiles'] = [file_entry(site, '70/mod_lesson/intro/a.pdf')]
    sync(*config_and_opts)
    del lesson['intro'], lesson['introfiles']

    changes, _ = sync(*config_and_opts)

    assert changed_files(changes) == []


def test_file_of_a_page_that_was_read_can_be_deleted_while_another_page_is_refused(config_and_opts, site):
    files = {page_id: [file_entry(site, f'80/mod_lesson/page_contents/{page_id}/p{page_id}.png')] for page_id in (1, 2)}

    def page_data(form):
        page_id = int(form['pageid'])
        return {'page': {'id': page_id}, 'contentfiles': files[page_id], 'pagecontent': 'x'}

    site.ws[PAGE_DATA] = page_data
    sync(*config_and_opts)
    forget_answers(*config_and_opts)
    files.update({1: [], 2: []})
    refuse_pages(site, 2)

    changes, _ = sync(*config_and_opts)

    assert [(file.content_filename, file.deleted) for file in changed_files(changes)] == [('p1.png', True)]


def test_new_file_is_downloaded_although_it_is_similar_to_a_kept_one(config_and_opts, site, workdir):
    site.ws[PAGE_DATA] = {
        'page': {'id': 1},
        'contentfiles': [file_entry(site, '80/mod_lesson/page_contents/1/old.png')],
        'pagecontent': 'x',
    }
    sync(*config_and_opts)
    forget_answers(*config_and_opts)
    refuse_pages(site, 1, 2)
    set_reached_pages(site, {}, answered=(1, 2, 7))
    other_lesson = {'id': 5, 'course': 101, 'coursemodule': 503, 'name': 'Matrices', 'intro': ''}
    site.ws['mod_lesson_get_lessons_by_courses']['lessons'].append(other_lesson)
    site.course_contents[101][0]['modules'].append({'id': 503, 'name': 'Matrices', 'modname': 'lesson'})
    attempt = site.ws[USER_ATTEMPT]
    site.ws[USER_ATTEMPT] = lambda form: (
        {'answerpages': [{'page': {'id': 7, 'lessonid': 5, 'qtype': 20}}]} if form['lessonid'] == '5' else attempt
    )
    page_data = site.ws[PAGE_DATA]
    new_page = {
        'page': {'id': 7},
        'contentfiles': [file_entry(site, '81/mod_lesson/page_contents/7/new.png')],
        'pagecontent': 'x',
    }
    site.ws[PAGE_DATA] = lambda form: new_page if form['pageid'] == '7' else page_data(form)

    sync(*config_and_opts)

    assert {path.name for path in workdir.rglob('*.png')} == {'old.png', 'new.png'}


def test_files_of_a_renamed_section_move_although_the_activity_can_not_be_read(config_and_opts, site):
    page = {
        'page': {'id': 1},
        'contentfiles': [file_entry(site, '80/mod_lesson/page_contents/1/a.png')],
        'pagecontent': 'x',
    }
    site.ws[PAGE_DATA] = page
    sync(*config_and_opts)
    site.course_contents[101][0]['name'] = 'Week One'
    forget_answers(*config_and_opts)
    refuse_pages(site, 2)

    changes, _ = sync(*config_and_opts)

    [picture] = [file for file in changed_files(changes) if file.content_filename == 'a.png']
    assert picture.moved


def test_refused_members_protect_only_the_submissions_of_others(config_and_opts, site):
    [course] = site.ws['mod_assign_get_assignments']['courses']
    course['assignments'][0]['introattachments'] = [file_entry(site, '71/mod_assign/introattachment/0/sheet.pdf')]
    site.ws['mod_assign_get_submissions'] = {'assignments': [{'assignmentid': 3, 'submissions': []}]}
    site.ws['core_enrol_get_enrolled_users'] = moodle_error('nopermissions', 'No permission')
    sync(*config_and_opts)
    course['assignments'][0]['introattachments'] = []

    changes, _ = sync(*config_and_opts)

    assert [(file.content_filename, file.deleted) for file in changed_files(changes)] == [('sheet.pdf', True)]


def test_refused_members_of_one_course_do_not_skip_the_next(config_and_opts, site, workdir):
    submission = {'userid': 9, 'groupid': 0, 'plugins': essay_plugins(site)}
    site.add_course(102, 'Analysis', [section(12, 'Week 1', [{'id': 601, 'name': 'Proof', 'modname': 'assign'}])])
    assignments = [{'id': 6, 'cmid': 601, 'name': 'Proof', 'intro': ''}]
    site.ws['mod_assign_get_assignments']['courses'].append({'id': 102, 'assignments': assignments})
    site.ws['mod_assign_get_submissions'] = {
        'assignments': [
            {'assignmentid': 3, 'submissions': [submission]},
            {'assignmentid': 6, 'submissions': [submission]},
        ]
    }
    site.ws['core_enrol_get_enrolled_users'] = lambda form: (
        moodle_error('nopermissions', 'No permission')
        if form['courseid'] == '101'
        else [{'id': 9, 'fullname': 'Other Student'}]
    )

    sync(*config_and_opts)

    assert any('Other Student' in str(path) for path in (workdir / 'Analysis').rglob('*'))


def test_unread_activity_outside_of_the_course_page_protects_no_other_activity(config_and_opts, site):
    contents = [
        {**file_entry(site, f'80/mod_resource/content/0/{name}'), 'type': 'file'} for name in ('1.txt', '2.txt')
    ]
    contents[1]['timemodified'] = 6
    # The assignment is known by its instance id 3 then
    resource = {'id': 3, 'name': 'Script', 'modname': 'resource', 'contents': contents}
    modules = site.course_contents[101][0]['modules']
    modules[:] = [module for module in modules if module['modname'] != 'assign'] + [resource]
    sync(*config_and_opts)
    forget_answers(*config_and_opts)
    site.ws[SUBMISSION_STATUS] = moodle_error('nopermission', 'No permission')
    resource['contents'] = contents[:1]

    changes, _ = sync(*config_and_opts)

    assert [(file.content_filename, file.deleted) for file in changed_files(changes)] == [('2.txt', True)]


def test_answers_survive_a_year_without_a_sync(config_and_opts, site):
    config, opts = config_and_opts
    sync(config, opts)
    with sqlite3.connect(StateRecorder(config, opts).db_file) as conn:
        conn.execute('UPDATE remembered_answers SET last_used = last_used - 366 * 24 * 60 * 60')
    site.calls.clear()

    sync(config, opts)
    sync(config, opts)

    assert calls_that_log_a_view(site) == []


def test_connection_error_of_a_known_activity_without_a_name_does_not_stop_the_sync(config_and_opts, site, monkeypatch):
    sync(*config_and_opts)
    site.ws['mod_assign_get_assignments']['courses'][0]['assignments'][0]['name'] = None
    site.report_change(ASSIGNMENT, 'grades')
    post = RequestHelper.async_post_with_server_time

    async def fail_for_submissions(self, function, *args, **kwargs):
        if function == SUBMISSION_STATUS:
            raise ConnectionError('Connection error: 500')
        return await post(self, function, *args, **kwargs)

    monkeypatch.setattr(RequestHelper, 'async_post_with_server_time', fail_for_submissions)

    changes, _ = sync(*config_and_opts)

    assert changed_files(changes) == []


TEN_PAGES = {page_id: f'Text {page_id}.' for page_id in range(1, 11)}


@pytest.fixture
def long_lesson(site):
    "The student read pages 1 to 3 of 10 and is at page 4."
    set_lesson(site, TEN_PAGES)
    set_reached_pages(site, {1: 2, 2: 3, 3: 4})
    return site


def pages_in(workdir):
    text = text_of(workdir, 'Vectors.html')
    return [page_id for page_id, page_text in TEN_PAGES.items() if page_text in text]


def requested_pages(site):
    return sorted(int(call['pageid']) for call in site.calls_of(PAGE_DATA))


def test_only_reached_pages_are_read_and_the_others_follow(config_and_opts, long_lesson, workdir, caplog):
    with caplog.at_level(logging.INFO):
        sync(*config_and_opts)
    first_pages = pages_in(workdir)
    long_lesson.calls.clear()
    unchanged, _ = sync(*config_and_opts)
    calls_without_progress = requested_pages(long_lesson)
    set_reached_pages(long_lesson, {1: 2, 2: 3, 3: 4, 4: 5})

    sync(*config_and_opts)

    assert first_pages == [1, 2, 3, 4]
    assert 'lessons (number of pages): Vectors (6). Set download_all_lesson_pages to true' in caplog.text
    assert changed_files(unchanged) == []
    assert calls_without_progress == []
    assert requested_pages(long_lesson) == [5]
    assert pages_in(workdir) == [1, 2, 3, 4, 5]


def test_option_reads_all_pages_and_they_stay_when_it_is_switched_off(config_and_opts, long_lesson, workdir):
    load = {'download_submissions': True, 'download_lessons': True, 'download_descriptions': True}
    sync(*load_configured(workdir, long_lesson, download_all_lesson_pages=True, **load))
    all_pages = pages_in(workdir)
    long_lesson.calls.clear()

    changes, _ = sync(*load_configured(workdir, long_lesson, **load))

    assert all_pages == list(TEN_PAGES)
    assert changed_files(changes) == []
    assert requested_pages(long_lesson) == []


def test_pages_of_all_attempts_count_as_reached(config_and_opts, long_lesson, workdir):
    set_reached_pages(long_lesson, {1: 6}, {1: 3})

    sync(*config_and_opts)

    assert pages_in(workdir) == [1, 3, 6]


def test_first_page_is_not_read_before_the_student_left_it(config_and_opts, long_lesson):
    "Moodle records only that the lesson was started."
    set_reached_pages(long_lesson, {})

    sync(*config_and_opts)

    assert requested_pages(long_lesson) == []


CONTENT, END_OF_BRANCH, CLUSTER, END_OF_CLUSTER, UNKNOWN_TYPE = 20, 21, 30, 31, 99


@pytest.mark.parametrize('qtype', [END_OF_BRANCH, CLUSTER, END_OF_CLUSTER, UNKNOWN_TYPE])
@pytest.mark.parametrize('reads_all_pages', [True, False])
def test_page_that_leads_to_another_one_is_read_only_with_the_option(workdir, site, qtype, reads_all_pages):
    "Behind a content page. For a cluster, Moodle shows and logs a random question."
    site.ws[USER_ATTEMPT]['answerpages'][1]['page']['qtype'] = qtype
    set_reached_pages(site, {1: 2})
    options = {'download_lessons': True, 'download_all_lesson_pages': reads_all_pages}

    sync(*load_configured(workdir, site, **options))

    assert requested_pages(site) == ([1, 2] if reads_all_pages else [1])


def test_lesson_without_its_cluster_counts_as_complete(config_and_opts, site):
    site.ws[USER_ATTEMPT]['answerpages'][1]['page']['qtype'] = CLUSTER
    set_reached_pages(site, {1: 2})

    changes, _ = sync(*config_and_opts)

    [lesson] = [file for file in changed_files(changes) if file.content_filename == 'Vectors']
    assert not lesson.lacks_parts


def test_pages_of_a_new_attempt_arrive_after_a_teacher_deleted_the_old_one(config_and_opts, long_lesson, workdir):
    set_reached_pages(long_lesson, {1: 2}, {})
    sync(*config_and_opts)
    set_reached_pages(long_lesson, {1: 2, 2: 3, 3: 4, 4: 5}, {})

    sync(*config_and_opts)

    assert pages_in(workdir) == [1, 2, 3, 4, 5]


@pytest.mark.parametrize(('attempts_count', 'expected_calls'), [(1.0, 2), (10**9, 100), (None, 1)])
def test_odd_number_of_attempts_does_not_stop_the_sync(config_and_opts, long_lesson, attempts_count, expected_calls):
    long_lesson.ws['mod_lesson_get_lesson_access_information'] = {'attemptscount': attempts_count}

    sync(*config_and_opts)

    assert len(long_lesson.calls_of('mod_lesson_get_questions_attempts')) == expected_calls


@pytest.mark.parametrize(
    'function',
    ['mod_lesson_get_lesson_access_information', 'mod_lesson_get_questions_attempts'],
)
def test_no_page_is_read_if_moodle_does_not_say_which_were_reached(config_and_opts, long_lesson, caplog, function):
    set_reached_pages(long_lesson, {})
    long_lesson.ws[function] = moodle_error('accessexception', 'Access control exception')

    with caplog.at_level(logging.INFO):
        sync(*config_and_opts)

    assert requested_pages(long_lesson) == []
    assert 'does not say which pages of the lesson "Vectors" you have reached' in caplog.text


@pytest.fixture
def archive_of_an_older_version(long_lesson, workdir):
    "The whole lesson is on disk, with a picture on page 9, and no answer is remembered."
    long_lesson.ws[USER_ATTEMPT]['answerpages'].append(
        {'page': {'id': 11, 'lessonid': 4, 'qtype': 21, 'timemodified': GRADED_AT + 5}}
    )
    page_data = long_lesson.ws[PAGE_DATA]
    picture = file_entry(long_lesson, '80/mod_lesson/page_contents/9/nine.png')
    long_lesson.ws[PAGE_DATA] = lambda form: (
        {'page': {'id': 1}, 'pagecontent': TEN_PAGES[1]}
        if form['pageid'] == '11'
        else {**page_data(form), 'contentfiles': [picture] if form['pageid'] == '9' else []}
    )
    options = {'download_submissions': True, 'download_lessons': True, 'download_descriptions': True}
    sync(*load_configured(workdir, long_lesson, download_all_lesson_pages=True, **options))
    config_and_opts = load_configured(workdir, long_lesson, **options)
    forget_answers(*config_and_opts)
    long_lesson.calls.clear()
    return config_and_opts


def lesson_files_on_disk(workdir):
    return {path.name: path.read_bytes() for path in (workdir / 'Linear Algebra' / 'Week 1' / 'Vectors').iterdir()}


def test_whole_lesson_of_an_older_version_stays_as_it_is(archive_of_an_older_version, long_lesson, workdir):
    before = lesson_files_on_disk(workdir)

    first_changes, _ = sync(*archive_of_an_older_version)
    # The teacher corrects a page the student has read, and one the student has not reached.
    pages = long_lesson.ws[USER_ATTEMPT]['answerpages']
    pages[0]['page']['timemodified'] = pages[7]['page']['timemodified'] = GRADED_AT + 100
    long_lesson.report_change(LESSON, 'pages')
    second_changes, _ = sync(*archive_of_an_older_version)

    assert changed_files(first_changes) == []
    assert changed_files(second_changes) == []
    assert lesson_files_on_disk(workdir) == before
    assert set(requested_pages(long_lesson)) == {1, 2, 3, 4}


def test_whole_lesson_of_an_older_version_is_updated_when_all_pages_are_reached(
    archive_of_an_older_version, long_lesson, workdir
):
    set_reached_pages(long_lesson, {}, answered=TEN_PAGES)
    unchanged, _ = sync(*archive_of_an_older_version)
    long_lesson.ws[USER_ATTEMPT]['answerpages'][0]['page']['timemodified'] = GRADED_AT + 100
    long_lesson.report_change(LESSON, 'pages')

    changes, _ = sync(*archive_of_an_older_version)

    assert changed_files(unchanged) == []
    assert [file.content_filename for file in changed_files(changes)] == ['Vectors']
    assert pages_in(workdir) == list(TEN_PAGES)


def test_page_added_behind_a_complete_lesson_does_not_hold_back_a_correction(config_and_opts, site, workdir):
    sync(*config_and_opts)
    set_lesson(site, {1: 'Corrected page', 2: 'Second page', 3: 'Third page'}, modified_at=GRADED_AT + 100)
    site.ws[USER_ATTEMPT]['answerpages'][2]['page']['timecreated'] = GRADED_AT + 90
    set_reached_pages(site, {}, answered=(1, 2))
    site.report_change(LESSON, 'pages')

    sync(*config_and_opts)

    text = text_of(workdir, 'Vectors.html')
    assert 'Corrected page' in text
    assert 'Third page' not in text


def test_page_added_behind_the_reached_ones_changes_nothing(config_and_opts, long_lesson):
    sync(*config_and_opts)
    long_lesson.ws[USER_ATTEMPT]['answerpages'].append(
        {'page': {'id': 12, 'lessonid': 4, 'qtype': 20, 'timemodified': GRADED_AT}}
    )

    changes, _ = sync(*config_and_opts)

    assert changed_files(changes) == []


def rename_section(site):
    site.course_contents[101][0]['name'] = 'Week One'


def test_whole_lesson_moves_with_its_renamed_section(archive_of_an_older_version, long_lesson, workdir):
    before = lesson_files_on_disk(workdir)
    rename_section(long_lesson)

    sync(*archive_of_an_older_version)
    unchanged, _ = sync(*archive_of_an_older_version)

    moved_lesson = workdir / 'Linear Algebra' / 'Week One' / 'Vectors' / 'Vectors.html'
    assert moved_lesson.read_bytes() == before['Vectors.html']
    assert len(list(workdir.rglob('Vectors*.html'))) == 1
    assert changed_files(unchanged) == []


def test_unread_submission_is_not_explained_by_a_similar_one(config_and_opts, site, workdir):
    sync(*config_and_opts)
    forget_answers(*config_and_opts)
    [course] = site.ws['mod_assign_get_assignments']['courses']
    course['assignments'].append({'id': 9, 'cmid': 509, 'name': 'Second essay', 'intro': ''})
    site.course_contents[101][0]['modules'].append({'id': 509, 'name': 'Second essay', 'modname': 'assign'})
    copy = file_entry(site, '61/assignsubmission_file/submission_files/2/essay.pdf', b'essay')
    copy['timemodified'] = 1_600_000_000
    submission = {'plugins': [{'type': 'file', 'fileareas': [{'files': [copy]}]}]}
    site.ws[SUBMISSION_STATUS] = lambda form: (
        moodle_error('dmlreadexception', 'Error reading from database')
        if form['assignid'] == '3'
        else {'lastattempt': {'submission': submission}}
    )

    changes, _ = sync(*config_and_opts)

    [new_file] = changed_files(changes)
    assert (new_file.module_id, new_file.moved, new_file.deleted) == (509, False, False)
    assert len(list(workdir.rglob('essay.pdf'))) == 2


def test_picture_of_an_unread_page_is_not_replaced_by_one_with_the_same_name(config_and_opts, long_lesson, workdir):
    page_data = long_lesson.ws[PAGE_DATA]
    pictures = {'2': [file_entry(long_lesson, '80/mod_lesson/page_contents/2/image.png', b'picture of page 2')]}
    long_lesson.ws[PAGE_DATA] = lambda form: {**page_data(form), 'contentfiles': pictures.get(form['pageid'], [])}
    sync(*config_and_opts)
    forget_answers(*config_and_opts)
    pictures['1'] = [file_entry(long_lesson, '80/mod_lesson/page_contents/1/image.png', b'picture of page 1')]
    set_reached_pages(long_lesson, {}, answered=(1,))

    sync(*config_and_opts)

    folder = workdir / 'Linear Algebra' / 'Week 1' / 'Vectors'
    assert (folder / 'image.png').read_bytes() == b'picture of page 2'
    assert (folder / 'image_01.png').read_bytes() == b'picture of page 1'


def test_attachment_can_be_deleted_while_the_submission_is_refused(config_and_opts, site):
    [course] = site.ws['mod_assign_get_assignments']['courses']
    course['assignments'][0]['introattachments'] = [file_entry(site, '71/mod_assign/introattachment/0/sheet.pdf')]
    sync(*config_and_opts)
    forget_answers(*config_and_opts)
    course['assignments'][0]['introattachments'] = []
    site.ws[SUBMISSION_STATUS] = moodle_error('dmlreadexception', 'Error reading from database')

    changes, _ = sync(*config_and_opts)

    assert [(file.content_filename, file.deleted) for file in changed_files(changes)] == [('sheet.pdf', True)]


def test_grade_with_another_time_is_no_change(config_and_opts, site):
    sync(*config_and_opts)
    site.ws[USER_ATTEMPT]['userstats']['completed'] = GRADED_AT + 100

    changes, _ = sync(*config_and_opts)

    assert 'grade' not in {file.content_filename for file in changed_files(changes)}


def test_lesson_stays_when_its_attempts_were_deleted(workdir, site):
    options = {'download_lessons': True, 'download_all_lesson_pages': True}
    config_and_opts = load_configured(workdir, site, **options)
    sync(*config_and_opts)
    forget_answers(*config_and_opts)
    site.ws[PAGE_DATA] = moodle_error('cannotfindtimer', 'Error: could not find lesson_timer records')

    changes, _ = sync(*config_and_opts)

    assert changed_files(changes) == []


def picture_in_text(site, address):
    site.add_file(address, b'picture')
    return f'<img src="{site.base_url}pluginfile.php/{address}">'


def test_pictures_in_texts_that_moodle_did_not_send_are_not_deleted(config_and_opts, site, workdir):
    [lesson] = site.ws['mod_lesson_get_lessons_by_courses']['lessons']
    lesson['intro'] = picture_in_text(site, '70/mod_lesson/intro/intro.png')
    comment = picture_in_text(site, '60/assignfeedback_comments/feedback/1/comment.png')
    site.ws[SUBMISSION_STATUS]['feedback']['plugins'] = [
        {'editorfields': [{'description': 'Feedback comments', 'text': comment}]}
    ]
    sync(*config_and_opts)
    forget_answers(*config_and_opts)
    files_on_disk = sorted(workdir.rglob('*.*'))
    del lesson['intro']
    site.ws[SUBMISSION_STATUS] = moodle_error('dmlreadexception', 'Error reading from database')

    changes, _ = sync(*config_and_opts)

    assert {'intro.png', 'comment.png'} <= {path.name for path in files_on_disk}
    assert changed_files(changes) == []
    assert sorted(workdir.rglob('*.*')) == files_on_disk


def test_picture_in_a_text_can_be_deleted_while_another_part_is_refused(config_and_opts, site):
    [course] = site.ws['mod_assign_get_assignments']['courses']
    course['assignments'][0]['intro'] = picture_in_text(site, '71/mod_assign/intro/sheet.png')
    sync(*config_and_opts)
    forget_answers(*config_and_opts)
    course['assignments'][0]['intro'] = 'No picture'
    site.ws[SUBMISSION_STATUS] = moodle_error('dmlreadexception', 'Error reading from database')

    changes, _ = sync(*config_and_opts)

    assert [file.content_filename for file in changed_files(changes) if file.deleted] == ['sheet.png']


def test_remembered_answers_do_not_hold_the_token(config_and_opts, site):
    site.add_file('60/a/b/1/x.png', b'picture')
    address = f'{site.base_url}webservice/pluginfile.php/60/a/b/1/x.png?token={TOKEN}'
    status = submission_status(site, grade='80 / 100')
    status['feedback']['plugins'] = [
        {'fileareas': [{'files': [{'filename': 'x.png', 'fileurl': address}]}]},
        {'editorfields': [{'description': 'Feedback comments', 'text': f'<img src="{address}">'}]},
    ]
    site.ws[SUBMISSION_STATUS] = status
    page_data = site.ws[PAGE_DATA]
    site.ws[PAGE_DATA] = lambda form: {**page_data(form), 'pagecontent': f'<img src="{address}">'}

    sync(*config_and_opts)
    changes, _ = sync(*config_and_opts)

    with sqlite3.connect(StateRecorder(*config_and_opts).db_file) as conn:
        answers = conn.execute('SELECT answer, request FROM remembered_answers').fetchall()
    assert any('x.png' in answer for answer, _ in answers)
    assert TOKEN not in str(answers)
    assert changed_files(changes) == []


def add_assignments(site, ids):
    for number in ids:
        assignment = {'id': number, 'cmid': 500 + number, 'name': f'Report {number}', 'intro': ''}
        site.ws['mod_assign_get_assignments']['courses'][0]['assignments'].append(assignment)
        site.course_contents[101][0]['modules'].append(
            {'id': 500 + number, 'name': assignment['name'], 'modname': 'assign'}
        )


def asked_assignments(site):
    return [call['assignid'] for call in site.calls_of(SUBMISSION_STATUS)]


@pytest.mark.parametrize('failing_part', ['another kind', 'another activity'])
def test_an_error_that_ends_the_scan_starts_no_more_requests(config_and_opts, site, monkeypatch, failing_part):
    config, opts = config_and_opts
    opts.max_parallel_api_calls = 1
    # Enough that some are still looked up in the database when the error comes
    add_assignments(site, range(10, 160))
    status = site.ws[SUBMISSION_STATUS]
    is_asked, has_failed = threading.Event(), threading.Event()

    def answer_after_the_error(_form):
        is_asked.set()
        assert has_failed.wait(LIMIT_SECONDS)
        return status

    async def fail_during_the_request(*_args, **_options):
        await wait_until_async(is_asked.is_set)
        has_failed.set()
        raise ConnectionError('Moodle is gone')

    site.ws[SUBMISSION_STATUS] = answer_after_the_error
    if failing_part == 'another kind':
        monkeypatch.setattr(LessonMod, 'fetch_mod_entries', fail_during_the_request)
    else:
        load = AssignMod.load_submissions

        async def load_or_fail(mod, assign):
            await (fail_during_the_request() if assign['id'] == 19 else load(mod, assign))

        monkeypatch.setattr(AssignMod, 'load_submissions', load_or_fail)
    with pytest.raises(ConnectionError, match='Moodle is gone'):
        asyncio.run(plan_sync(Session(opts, config), RunControl()))

    # A few of the 151 can still be sent before the error has reached every level that cancels its requests.
    assert len(asked_assignments(site)) < 20


def test_a_stop_lets_the_running_requests_finish_and_no_activity_is_asked_twice(config_and_opts, site):
    config, opts = config_and_opts
    opts.max_parallel_api_calls = 1
    more_ids = range(10, 20)
    add_assignments(site, more_ids)
    status = site.ws[SUBMISSION_STATUS]
    control = RunControl()

    def stop_before_the_answer(_form):
        control.request_stop()
        return status

    site.ws[SUBMISSION_STATUS] = stop_before_the_answer
    session = Session(opts, config)
    with pytest.raises(RunStoppedError):
        asyncio.run(plan_sync(session, control))
    asked_before_the_stop = asked_assignments(site)
    site.ws[SUBMISSION_STATUS] = status
    asyncio.run(plan_sync(session, RunControl()))

    assert 0 < len(asked_before_the_stop) < len(more_ids)
    assert sorted(asked_assignments(site)) == sorted(['3', *map(str, more_ids)])
