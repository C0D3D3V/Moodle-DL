"""Submissions and lessons are read through functions that log a view, so only again after a change."""

import asyncio
import logging
import sqlite3
import time

import pytest

from moodle_dl.answer_store import AnswerStore
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestHelper
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import moodle_error, section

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


def set_lesson(site, pages, modified_at=GRADED_AT, earned=5):
    site.ws[USER_ATTEMPT] = {
        'answerpages': [{'page': {'id': page_id, 'lessonid': 4, 'timemodified': modified_at}} for page_id in pages],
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
