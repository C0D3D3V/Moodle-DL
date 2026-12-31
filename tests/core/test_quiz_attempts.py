"""Attempts of a quiz and the files that a student handed in with an answer"""

import sqlite3
from contextlib import closing

import pytest

from tests.conftest import load_configured, sync
from tests.fake_moodle import section
from tests.fake_quiz import REVIEW, SUMMARY, add_quiz, answered_question, attempt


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
