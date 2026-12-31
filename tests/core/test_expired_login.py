"""A login that expires before or during a run is told apart from every other problem, and costs no file."""

import sqlite3
from contextlib import closing

import pytest
from werkzeug import Response

from moodle_dl.core.courses import fetch_courses
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.sync import sync
from moodle_dl.failures import ExpiredLoginError, RunFailureKind, classify_failed_run
from tests.conftest import load_configured
from tests.fake_moodle import TOKEN, add_course_with_two_files, file_error, moodle_error

QUIZ = {'id': 5, 'coursemodule': 705, 'course': 202, 'name': 'Quiz', 'intro': '', 'introfiles': [], 'timemodified': 1}


@pytest.fixture
def site(fake_moodle):
    "With an attempt of a quiz, whose refused answer looks like a missing right"
    add_course_with_two_files(fake_moodle, b'%PDF-1.4 x')
    fake_moodle.course_contents[202][0]['modules'].append({'id': 705, 'name': 'Quiz', 'modname': 'quiz', 'instance': 5})
    fake_moodle.ws |= {
        'mod_quiz_get_quizzes_by_courses': {'quizzes': [QUIZ], 'warnings': []},
        'mod_quiz_get_user_attempts': {'attempts': [{'id': 1, 'state': 'finished', 'timemodified': 1}]},
        'mod_quiz_get_user_quiz_attempts': {'attempts': [{'id': 1, 'state': 'finished', 'timemodified': 1}]},
        'mod_quiz_get_attempt_review': {'questions': [{'html': '<p>Why?</p>'}]},
    }
    return fake_moodle


@pytest.fixture
def run(workdir, site):
    config, opts = load_configured(workdir, site, userid=7, version=2024100700, download_quizzes=True)
    return lambda: sync(Session(opts, config), RunControl(), [])


def entries(workdir) -> list[tuple]:
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as database:
        return database.execute(
            'SELECT content_filename, modified, deleted, moved FROM files ORDER BY content_filename'
        ).fetchall()


FUNCTIONS = [
    'core_webservice_get_site_info',
    'core_enrol_get_users_courses',
    'core_course_get_contents',
    'mod_quiz_get_quizzes_by_courses',
    'mod_quiz_get_attempt_review',
]


@pytest.mark.parametrize('function', FUNCTIONS)
def test_a_login_that_expires_during_a_scan_ends_it_and_no_file_counts_as_deleted(run, workdir, site, function):
    run()
    before = entries(workdir)
    assert len(before) == 3
    # Otherwise the list of quizzes is not asked for.
    site.report_change(QUIZ['coursemodule'], 'configuration')
    site.expires_before = function

    with pytest.raises(ExpiredLoginError):
        run()

    assert entries(workdir) == before
    site.accepted_tokens.add(TOKEN)
    assert run() == []
    assert entries(workdir) == before


def test_what_arrived_before_the_login_expired_stays_and_the_next_run_finds_the_rest(run, workdir, site):
    site.expires_before = 'stalled.pdf'

    with pytest.raises(ExpiredLoginError):
        run()
    first = [name for name, *_ in entries(workdir)]
    site.accepted_tokens.add(TOKEN)
    run()

    assert 'stalled.pdf' not in first
    names = [name for name, *_ in entries(workdir)]
    assert {'done.pdf', 'stalled.pdf'} < set(names)
    assert len(names) == len(set(names)) == 3


OTHER_PROBLEMS = {
    'maintenance': (moodle_error('sitemaintenance', 'Later'), RunFailureKind.MAINTENANCE),
    'maintenance of the server': (lambda _form: Response('Later', 503), RunFailureKind.MAINTENANCE),
    'policy': (moodle_error('sitepolicynotagreed', 'Agree'), RunFailureKind.BROWSER),
    'service for apps switched off': (moodle_error('accessexception', 'Not available'), RunFailureKind.APP_ACCESS),
    'web services switched off': (lambda _form: Response('', 403), RunFailureKind.APP_ACCESS),
    'a web page': (lambda _form: Response('<html>Blocked</html>'), RunFailureKind.APP_ACCESS),
}


@pytest.mark.parametrize('does_the_first_call_work', [True, False])
@pytest.mark.parametrize(('answer', 'kind'), OTHER_PROBLEMS.values(), ids=OTHER_PROBLEMS)
def test_other_problems_are_no_expired_login(run, site, answer, kind, does_the_first_call_work):
    for function in FUNCTIONS[does_the_first_call_work:]:
        site.ws[function] = answer

    with pytest.raises(Exception) as error:  # noqa: PT011
        run()

    assert classify_failed_run(error.value) is kind


def test_a_missing_connection_is_no_expired_login(run, monkeypatch):
    def fail(*_, **__):
        raise ConnectionError('no route')

    monkeypatch.setattr('moodle_dl.moodle.request_helper.RequestHelper.post', fail)

    with pytest.raises(ConnectionError, match='no route'):
        run()


def test_a_closed_function_does_not_end_the_run(run, workdir, site):
    site.ws['mod_quiz_get_attempt_review'] = moodle_error('accessexception', 'Access control exception')

    run()

    assert {'done.pdf', 'stalled.pdf'} <= {name for name, *_ in entries(workdir)}


def test_the_check_of_the_login_keeps_the_recorded_answers(workdir, site):
    config, opts = load_configured(workdir, site, userid=7, version=2024100700, download_quizzes=True)
    opts.log_responses = True
    site.ws['mod_quiz_get_attempt_review'] = moodle_error('accessexception', 'Access control exception')

    sync(Session(opts, config), RunControl(), [])

    assert 'Function: core_course_get_contents' in (workdir / 'responses.log').read_text(encoding='utf-8')


@pytest.mark.parametrize('function', ['core_webservice_get_site_info', 'core_enrol_get_users_courses'])
def test_the_list_of_courses_tells_an_expired_login_apart(workdir, site, function):
    config, opts = load_configured(workdir, site, userid=7, version=2024100700)
    session = Session(opts, config)
    site.expires_before = function

    with pytest.raises(ExpiredLoginError):
        fetch_courses(session)


def test_downloads_that_are_switched_off_are_failed_files_and_no_expired_login(run, site):
    site.file_errors[''] = file_error('accessexception', 'Web services are not enabled')

    assert len(run()) == 1
