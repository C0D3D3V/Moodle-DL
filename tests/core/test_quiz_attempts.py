"""Attempts of a quiz and the files that a student handed in with an answer"""

import sqlite3
from contextlib import closing

import pytest

from moodle_dl.moodle.mods import quiz
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import moodle_error, section
from tests.fake_quiz import REVIEW, SUMMARY, add_quiz, answered_question, attempt

OLD_LIST = 'mod_quiz_get_user_attempts'
NEW_LIST = 'mod_quiz_get_user_quiz_attempts'
OPEN_STATES = ['inprogress', 'overdue', 'submitted', 'notstarted', 'someday', None]


@pytest.fixture
def site(fake_moodle):
    "A finished attempt and one that was given up. Two questions of each have a file with the same name."
    fake_moodle.add_course(101, 'Algebra', [section(11, 'Week 1', [{'id': 602, 'name': 'Quiz', 'modname': 'quiz'}])])
    add_quiz(fake_moodle, attempt(2, 'finished'), attempt(3, 'abandoned'))
    questions = {
        attempt_id: [answered_question(fake_moodle, int(attempt_id), 'solution.pdf', slot=slot) for slot in (1, 2)]
        for attempt_id in ('2', '3')
    }
    fake_moodle.ws[REVIEW] = lambda form: {'questions': questions[form['attemptid']]}
    return fake_moodle


@pytest.fixture
def configured(workdir, site):
    return load_configured(workdir, site, download_quizzes=True)


@pytest.fixture
def archive_with_open_attempt(workdir, site, configured, monkeypatch):
    "Older versions also saved the page of an open attempt, but not its files."
    add_quiz(site, attempt(2, 'finished'), attempt(3, 'inprogress'))
    review = site.ws[REVIEW]

    def review_without_files_of_open_attempt(form):
        questions = review(form)['questions']
        if form['attemptid'] == '3':
            questions = [{**question, 'responsefileareas': []} for question in questions]
        return {'questions': questions}

    with monkeypatch.context() as patch:
        patch.setitem(site.ws, REVIEW, review_without_files_of_open_attempt)
        patch.setattr(quiz, '_STATES_WITH_REVIEW', ('finished', 'inprogress'))
        sync(*configured)
    assert 'Quiz (attempt 3 inprogress).html' in saved_files(workdir)
    site.calls.clear()
    site.downloads.clear()


def saved_files(workdir) -> dict[str, bytes]:
    folder = workdir / 'Algebra' / 'Week 1' / 'Quiz'
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*') if path.is_file()}


def deleted_names(workdir) -> set[str]:
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as database:
        return {name for (name,) in database.execute('SELECT content_filename FROM files WHERE deleted = 1')}


def test_files_of_answers_arrive_next_to_each_other(workdir, site, configured):
    _, failed = sync(*configured)

    files = saved_files(workdir)
    pages = {'Quiz (attempt 2 finished).html', 'Quiz (attempt 3 abandoned).html'}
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


@pytest.mark.parametrize('state', OPEN_STATES)
def test_an_attempt_that_is_not_finished_is_not_read(workdir, site, configured, state):
    add_quiz(site, attempt(2, 'finished'), attempt(3, state))

    _, failed = sync(*configured)

    assert failed == []
    assert site.calls_of(SUMMARY) == []
    assert [call['attemptid'] for call in site.calls_of(REVIEW)] == ['2']
    assert not any('attempt 3' in name for name in saved_files(workdir))


@pytest.mark.usefixtures('archive_with_open_attempt')
@pytest.mark.parametrize('state', OPEN_STATES)
def test_what_is_saved_of_an_open_attempt_stays(workdir, site, configured, state):
    files = saved_files(workdir)
    add_quiz(site, attempt(2, 'finished'), attempt(3, state))

    changes, _ = sync(*configured)

    assert changed_files(changes) == []
    assert saved_files(workdir) == files
    assert deleted_names(workdir) == set()


@pytest.mark.usefixtures('archive_with_open_attempt')
def test_the_finished_attempt_takes_the_place_of_the_open_one(workdir, site, configured):
    files = saved_files(workdir)
    add_quiz(site, attempt(2, 'finished'), attempt(3, 'finished', timemodified=1_790_000_500))

    changes, _ = sync(*configured)

    assert set(saved_files(workdir)) == {
        *files.keys() - {'Quiz (attempt 3 inprogress).html'},
        'Quiz (attempt 3 inprogress)_old.html',
        'Quiz (attempt 3 finished).html',
        'attempt 3/question 1/solution.pdf',
        'attempt 3/question 2/solution.pdf',
    }
    assert [file.old_file.content_filename for file in changed_files(changes) if file.modified] == [
        'Quiz (attempt 3 inprogress)'
    ]
    assert len(site.downloads) == 2
    assert deleted_names(workdir) == set()

    assert changed_files(sync(*configured)[0]) == []


def test_the_folder_has_the_number_that_the_student_sees(workdir, site, configured):
    question = answered_question(site, 2, 'solution.pdf', slot=4)
    site.ws[REVIEW] = {'questions': [{**question, 'questionnumber': '1/a'}]}
    add_quiz(site, attempt(2, 'finished'))

    sync(*configured)

    assert 'attempt 2/question 1_a/solution.pdf' in saved_files(workdir)


@pytest.mark.parametrize('areas', [[], [{'area': 'attachments'}]], ids=str)
def test_a_question_without_files_costs_nothing(workdir, site, configured, areas):
    site.ws[REVIEW] = {'questions': [{'slot': 1, 'html': None, 'responsefileareas': areas}]}

    _, failed = sync(*configured)

    assert failed == []
    assert 'Quiz (attempt 2 finished).html' in saved_files(workdir)


@pytest.mark.parametrize(
    'question',
    [
        None,
        {'html': 5},
        {'responsefileareas': None},
        {'responsefileareas': ['attachments']},
        {'responsefileareas': [{'files': None}]},
        {'responsefileareas': [{'files': ['solution.pdf']}]},
        {'responsefileareas': [{'files': [{'filename': 'solution.pdf', 'fileurl': 5}]}]},
    ],
    ids=str,
)
def test_a_damaged_question_costs_only_its_attempt(workdir, site, configured, question):
    sync(*configured)
    files = saved_files(workdir)
    good_answer = site.ws[REVIEW]
    add_quiz(site, attempt(2, 'finished'), attempt(3, 'abandoned'), attempt(4, 'finished'))
    site.ws[REVIEW] = lambda form: (
        {'questions': [question]} if form['attemptid'] == '2' else good_answer({'attemptid': '3'})
    )

    sync(*configured)

    assert set(files) < set(saved_files(workdir))
    assert 'Quiz (attempt 4 finished).html' in saved_files(workdir)
    assert deleted_names(workdir) == set()


def test_an_answer_that_is_no_object_costs_only_its_attempt(workdir, site, configured):
    good_answer = site.ws[REVIEW]
    site.ws[REVIEW] = lambda form: 'no object' if form['attemptid'] == '2' else good_answer(form)

    _, failed = sync(*configured)

    assert failed == []
    assert 'Quiz (attempt 3 abandoned).html' in saved_files(workdir)


@pytest.mark.parametrize('missing', ['filename', 'fileurl'])
def test_a_file_without_name_or_address_costs_no_other_file(workdir, site, configured, missing):
    question = answered_question(site, 2, 'broken.pdf', 'solution.pdf')
    question['responsefileareas'][0]['files'][0][missing] = None
    site.ws[REVIEW] = {'questions': [question]}
    add_quiz(site, attempt(2, 'finished'))

    sync(*configured)

    assert {'Quiz (attempt 2 finished).html', 'attempt 2/question 1/solution.pdf'} <= set(saved_files(workdir))


@pytest.mark.parametrize(
    'answer',
    [
        {'attempts': None},
        {'attempts': ['5']},
        {'attempts': [None]},
        moodle_error('accessexception', 'Access control exception'),
        moodle_error('nopermissions', 'You may not see this'),
    ],
    ids=str,
)
def test_a_list_of_attempts_that_can_not_be_read_costs_only_its_quiz(workdir, site, configured, answer):
    sync(*configured)
    files = saved_files(workdir)
    quizzes = site.ws['mod_quiz_get_quizzes_by_courses']['quizzes']
    quizzes.append({**quizzes[0], 'id': 9, 'coursemodule': 603, 'name': 'Other quiz'})
    site.course_contents[101][0]['modules'].append({'id': 603, 'name': 'Other quiz', 'modname': 'quiz'})
    site.ws[OLD_LIST] = lambda form: {'attempts': [attempt(3, 'finished')]} if form['quizid'] == '9' else answer

    sync(*configured)

    assert (workdir / 'Algebra' / 'Week 1' / 'Other quiz' / 'Other quiz (attempt 3 finished).html').is_file()
    assert saved_files(workdir) == files
    assert deleted_names(workdir) == set()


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


def test_an_unknown_state_hides_no_change_of_another_attempt(workdir, site, configured):
    sync(*configured)
    add_quiz(site, attempt(2, 'finished'), attempt(3, 'someday'))
    site.ws[REVIEW] = moodle_error('noreview', 'You are not allowed to review this attempt')

    sync(*configured)

    assert deleted_names(workdir) == {'Quiz (attempt 2 finished)', 'solution.pdf'}
