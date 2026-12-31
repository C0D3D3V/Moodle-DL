"""Attempts of a quiz and the files that a student handed in with an answer"""

import sqlite3
import time
from contextlib import closing

import pytest

from moodle_dl.moodle.request_helper import RequestHelper
from tests.conftest import load_configured, sync
from tests.fake_moodle import moodle_error, section
from tests.fake_quiz import REVIEW, SUMMARY, add_quiz, answered_question, attempt

OLD_LIST = 'mod_quiz_get_user_attempts'
NEW_LIST = 'mod_quiz_get_user_quiz_attempts'
HOUR = 3600


@pytest.fixture
def site(fake_moodle):
    "A finished attempt and an open one. Two questions of each have a file with the same name."
    fake_moodle.add_course(101, 'Algebra', [section(11, 'Week 1', [{'id': 602, 'name': 'Quiz', 'modname': 'quiz'}])])
    add_quiz(fake_moodle, attempt(2, 'finished'), attempt(3, 'inprogress'))
    for function, attempt_id in ((REVIEW, 2), (SUMMARY, 3)):
        fake_moodle.ws[function] = {
            'questions': [answered_question(fake_moodle, attempt_id, 'solution.pdf', slot=slot) for slot in (1, 2)]
        }
    return fake_moodle


@pytest.fixture
def configured(workdir, site):
    return load_configured(workdir, site, download_quizzes=True)


def saved_files(workdir) -> dict[str, bytes]:
    folder = workdir / 'Algebra' / 'Week 1' / 'Quiz'
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*') if path.is_file()}


def deleted_names(workdir) -> set[str]:
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as database:
        return {name for (name,) in database.execute('SELECT content_filename FROM files WHERE deleted = 1')}


def test_files_of_answers_arrive_next_to_each_other(workdir, site, configured):
    _, failed = sync(*configured)

    files = saved_files(workdir)
    pages = {'Quiz (attempt 2 finished).html', 'Quiz (attempt 3 inprogress).html'}
    assert failed == []
    assert pages <= set(files)
    assert {name: content for name, content in files.items() if name not in pages} == {
        'attempt 2/question 1/solution.pdf': b'%PDF attempt 2, slot 1, solution.pdf',
        'attempt 2/question 2/solution.pdf': b'%PDF attempt 2, slot 2, solution.pdf',
        'attempt 3/question 1/solution.pdf': b'%PDF attempt 3, slot 1, solution.pdf',
        'attempt 3/question 2/solution.pdf': b'%PDF attempt 3, slot 2, solution.pdf',
    }


def test_a_second_sync_downloads_nothing(workdir, site, configured):
    sync(*configured)
    files = saved_files(workdir)
    site.downloads.clear()

    sync(*configured)

    assert site.downloads == []
    assert saved_files(workdir) == files
    assert deleted_names(workdir) == set()


def test_files_stay_in_their_place_when_the_attempt_is_finished(workdir, site, configured):
    sync(*configured)
    summary = site.ws[SUMMARY]
    review = site.ws[REVIEW]
    add_quiz(site, attempt(2, 'finished'), attempt(3, 'finished'))
    site.ws[REVIEW] = lambda form: summary if form['attemptid'] == '3' else review
    site.downloads.clear()

    sync(*configured)

    assert site.downloads == []
    assert deleted_names(workdir) == {'Quiz (attempt 3 inprogress)'}


def test_the_folder_has_the_number_that_the_student_sees(workdir, site, configured):
    question = answered_question(site, 2, 'solution.pdf', slot=4)
    site.ws[REVIEW] = {'questions': [{**question, 'questionnumber': '1/a'}]}

    sync(*configured)

    assert 'attempt 2/question 1_a/solution.pdf' in saved_files(workdir)


@pytest.mark.parametrize(
    'areas', [None, [], [{'area': 'attachments'}], [{'area': 'attachments', 'files': None}]], ids=str
)
def test_a_question_without_files_costs_nothing(workdir, site, configured, areas):
    site.ws[REVIEW] = {'questions': [{'slot': 1, 'html': None, 'responsefileareas': areas}]}

    _, failed = sync(*configured)

    assert failed == []
    assert 'Quiz (attempt 2 finished).html' in saved_files(workdir)


@pytest.mark.parametrize(
    ('offered', 'used', 'unused'), [({OLD_LIST}, OLD_LIST, NEW_LIST), ({OLD_LIST, NEW_LIST}, NEW_LIST, OLD_LIST)]
)
def test_attempts_are_listed_with_the_newest_function_of_the_site(workdir, site, configured, offered, used, unused):
    site.offered_functions = {'core_webservice_get_site_info', 'mod_quiz_get_quizzes_by_courses', *offered}
    site.ws[NEW_LIST] = site.ws[OLD_LIST]

    sync(*configured)

    assert len(site.calls_of(used)) == 1
    assert site.calls_of(unused) == []
    assert 'Quiz (attempt 2 finished).html' in saved_files(workdir)


@pytest.mark.parametrize('state', ['inprogress', 'overdue'])
@pytest.mark.parametrize('seconds_left', [-HOUR, 60], ids=['over', 'over soon'])
def test_an_attempt_whose_time_can_be_over_is_not_read(workdir, site, configured, state, seconds_left):
    sync(*configured)
    files = saved_files(workdir)
    site.calls.clear()
    add_quiz(site, attempt(2, 'finished'), attempt(3, state, ends=int(time.time()) + seconds_left))

    sync(*configured)

    assert site.calls_of(SUMMARY) == []
    assert saved_files(workdir) == files
    assert deleted_names(workdir) == set()


@pytest.mark.parametrize('ends', ['soon', 0], ids=str)
def test_an_open_attempt_without_a_clear_end_is_not_read(site, configured, ends):
    add_quiz(site, attempt(3, 'inprogress', ends=ends))

    sync(*configured)

    assert site.calls_of(SUMMARY) == []


def test_an_open_attempt_that_does_not_tell_its_end_is_not_read(site, configured):
    without_end = attempt(3, 'inprogress')
    del without_end['timecheckstate']
    add_quiz(site, without_end)

    sync(*configured)

    assert site.calls_of(SUMMARY) == []


@pytest.mark.parametrize(('site_is_ahead_by', 'calls'), [(0, 1), (2 * HOUR, 0), (None, 1)], ids=str)
def test_the_clock_of_the_site_decides_whether_the_time_is_over(site, configured, monkeypatch, site_is_ahead_by, calls):
    now = int(time.time())
    add_quiz(site, attempt(3, 'inprogress', ends=now + HOUR))
    site_time = None if site_is_ahead_by is None else now + site_is_ahead_by
    monkeypatch.setattr(RequestHelper, '_parse_server_time', staticmethod(lambda _date: site_time))

    sync(*configured)

    assert len(site.calls_of(SUMMARY)) == calls


@pytest.mark.parametrize(
    ('state', 'function'), [('inprogress', SUMMARY), ('overdue', SUMMARY), ('finished', REVIEW), ('abandoned', REVIEW)]
)
def test_each_state_that_a_student_can_open_is_saved(workdir, site, configured, state, function):
    site.ws[function] = {'questions': [answered_question(site, 3, 'solution.pdf')]}
    add_quiz(site, attempt(3, state, ends=int(time.time()) + HOUR))

    sync(*configured)

    assert set(saved_files(workdir)) == {f'Quiz (attempt 3 {state}).html', 'attempt 3/question 1/solution.pdf'}


@pytest.mark.parametrize('state', ['submitted', 'notstarted', 'someday'])
def test_a_state_that_can_not_be_read_deletes_nothing(workdir, site, configured, state):
    sync(*configured)
    files = saved_files(workdir)
    site.calls.clear()
    add_quiz(site, attempt(2, 'finished'), attempt(3, state))

    sync(*configured)

    assert site.calls_of(SUMMARY) == []
    assert [call['attemptid'] for call in site.calls_of(REVIEW)] == ['2']
    assert saved_files(workdir) == files
    assert deleted_names(workdir) == set()


def test_an_unknown_state_hides_no_change_of_another_attempt(workdir, site, configured):
    sync(*configured)
    add_quiz(site, attempt(2, 'finished'), attempt(3, 'someday'))
    site.ws[REVIEW] = moodle_error('noreview', 'You are not allowed to review this attempt')

    sync(*configured)

    assert deleted_names(workdir) == {'Quiz (attempt 2 finished)', 'solution.pdf'}
