"""
Moodle logs "access prevented" in the name of the student when it lists a quiz that needs the Safe Exam Browser, and
leaves out `hasquestions`. So a sync asks for the list of such a course only after one of its quizzes changed. Here the
course 101 has such an exam, and 202 has none.
"""

import json
import sqlite3
from dataclasses import replace

import pytest

from moodle_dl.answer_store import AnswerStore
from moodle_dl.database import StateRecorder
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import moodle_error, section
from tests.fake_quiz import REVIEW, answered_question, attempt

LIST = 'mod_quiz_get_quizzes_by_courses'
CHECK = 'core_course_check_updates'
EXAM, EXERCISE, OTHER = 701, 702, 703


class Quizzes:
    def __init__(self, site):
        self.site = site
        self.quizzes = {}
        site.ws[LIST] = self._list

    def _list(self, form):
        asked = {int(value) for key, value in form.items() if key.startswith('courseids[')}
        return {'quizzes': [json.loads(json.dumps(quiz)) for quiz in self.quizzes.values() if quiz['course'] in asked]}

    def add(self, course_id, module_id, name, **fields):
        self.quizzes[module_id] = {
            'id': module_id - 700,
            'course': course_id,
            'coursemodule': module_id,
            'name': name,
            'intro': f'Welcome to {name}',
            'introfiles': [],
            'hasquestions': 1,
            **fields,
        }
        self.site.course_contents[course_id][0]['modules'].append(
            {'id': module_id, 'name': name, 'modname': 'quiz', 'instance': module_id - 700, 'uservisible': True}
        )

    def need_exam_browser(self, module_id):
        del self.quizzes[module_id]['hasquestions']

    def remove(self, course_id, module_id):
        del self.quizzes[module_id]
        self.remove_from_page(course_id, module_id)

    def remove_from_page(self, course_id, module_id):
        modules = self.site.course_contents[course_id][0]['modules']
        modules[:] = [module for module in modules if module['id'] != module_id]

    def asked_courses(self):
        "The course ids of each call since the last question"
        calls = [
            sorted(int(value) for key, value in call.items() if key.startswith('courseids['))
            for call in self.site.calls_of(LIST)
        ]
        self.site.calls.clear()
        return calls


@pytest.fixture
def quizzes(fake_moodle):
    for course_id, name in ((101, 'Analysis'), (202, 'Physics')):
        fake_moodle.add_course(course_id, name, [section(course_id, 'Week 1', [])])
    quizzes = Quizzes(fake_moodle)
    quizzes.add(101, EXAM, 'Exam')
    quizzes.need_exam_browser(EXAM)
    quizzes.add(101, EXERCISE, 'Exercise')
    quizzes.add(202, OTHER, 'Other')
    return quizzes


@pytest.fixture
def configured(workdir, quizzes):
    # Without download_quizzes, a quiz that is gone is not reported.
    quizzes.site.ws['mod_quiz_get_user_attempts'] = {'attempts': []}
    return load_configured(workdir, quizzes.site, download_descriptions=True, download_quizzes=True)


def execute(configured, statement):
    with sqlite3.connect(StateRecorder(*configured).db_file) as connection:
        return connection.execute(statement).fetchall()


def deleted_modules(configured):
    return {row[0] for row in execute(configured, 'SELECT module_id FROM files WHERE deleted = 1')}


def texts(workdir):
    return {path.parent.name: path.read_text(encoding='utf-8').strip() for path in workdir.rglob('Quiz intro.md')}


def test_a_sync_without_a_change_does_not_ask_for_the_course_with_the_exam(workdir, quizzes, configured):
    sync(*configured)
    assert quizzes.asked_courses() == [[101, 202]]
    assert texts(workdir)['Exam'] == 'Welcome to Exam'

    changes, failed = sync(*configured)

    assert quizzes.asked_courses() == [[202]]
    assert changed_files(changes) == failed == []
    assert deleted_modules(configured) == set()


@pytest.mark.parametrize('area', ['configuration', 'introfiles'])
def test_a_changed_introduction_arrives(workdir, quizzes, configured, area):
    sync(*configured)
    quizzes.asked_courses()
    quizzes.quizzes[EXAM]['intro'] = 'Now in room 5'
    address = quizzes.site.add_file('71/mod_quiz/intro/0/plan.pdf', b'%PDF')
    quizzes.quizzes[EXAM]['introfiles'] = [{'filename': 'plan.pdf', 'filepath': '/', 'fileurl': address}]
    quizzes.site.report_change(EXAM, area)

    changes, _ = sync(*configured)

    assert quizzes.asked_courses() == [[101, 202]]
    assert {file.content_filename for file in changed_files(changes)} == {'Quiz intro', 'plan.pdf'}
    assert texts(workdir)['Exam'] == 'Now in room 5'


@pytest.mark.parametrize('area', ['attempts', 'grades', 'questions', 'gradeitems', 'completion'])
def test_what_the_list_does_not_show_is_no_reason_to_ask(quizzes, configured, area):
    sync(*configured)
    quizzes.asked_courses()
    quizzes.site.report_change(EXAM, area)

    sync(*configured)

    assert quizzes.asked_courses() == [[202]]


def test_a_new_attempt_arrives_without_the_list(workdir, quizzes):
    site = quizzes.site
    site.ws['mod_quiz_get_user_attempts'] = {'attempts': []}
    site.ws[REVIEW] = {'questions': [answered_question(site, 5, 'answer.pdf')]}
    configured = load_configured(workdir, site, download_quizzes=True)
    sync(*configured)
    quizzes.asked_courses()
    site.ws['mod_quiz_get_user_attempts'] = lambda form: {
        'attempts': [attempt(5, 'finished')] if form['quizid'] == '1' else []
    }
    site.report_change(EXAM, 'attempts')

    changes, failed = sync(*configured)

    assert quizzes.asked_courses() == [[202]]
    assert failed == []
    assert 'answer.pdf' in {file.content_filename for file in changed_files(changes)}


def test_a_new_quiz_arrives(workdir, quizzes, configured):
    sync(*configured)
    quizzes.asked_courses()
    quizzes.add(101, 704, 'Second')

    sync(*configured)

    assert quizzes.asked_courses() == [[101, 202]]
    assert 'Second' in texts(workdir)


def test_a_quiz_that_is_gone_counts_as_deleted_and_the_others_stay(quizzes, configured):
    sync(*configured)
    quizzes.asked_courses()
    quizzes.remove(101, EXERCISE)

    sync(*configured)
    assert quizzes.asked_courses() == [[101, 202]]
    assert deleted_modules(configured) == {EXERCISE}

    sync(*configured)
    assert quizzes.asked_courses() == [[202]]


def test_a_quiz_that_is_not_available_yet_is_asked_for_when_it_opens(workdir, quizzes, configured):
    hidden = quizzes.quizzes.pop(EXAM)
    module = quizzes.site.course_contents[101][0]['modules'][0]
    module['uservisible'] = False
    sync(*configured)
    assert 'Exam' not in texts(workdir)
    quizzes.asked_courses()

    module['uservisible'] = True
    quizzes.quizzes[EXAM] = hidden
    sync(*configured)

    assert quizzes.asked_courses() == [[101, 202]]
    assert 'Exam' in texts(workdir)


def test_a_quiz_that_moodle_lists_but_does_not_show_on_the_course_page_stays(quizzes, configured):
    quizzes.remove_from_page(101, EXAM)
    sync(*configured)
    quizzes.asked_courses()

    sync(*configured)
    assert quizzes.asked_courses() == [[202]]
    assert deleted_modules(configured) == set()

    quizzes.site.report_change(EXAM, 'configuration')
    sync(*configured)
    assert quizzes.asked_courses() == [[101, 202]]


def test_a_quiz_that_was_missing_in_the_list_is_asked_for_again(workdir, quizzes, configured):
    left_out = quizzes.quizzes.pop(EXAM)
    sync(*configured)
    quizzes.asked_courses()
    quizzes.quizzes[EXAM] = left_out

    sync(*configured)

    assert quizzes.asked_courses() == [[101, 202]]
    assert 'Exam' in texts(workdir)


def test_a_full_sync_asks_for_everything(workdir, quizzes, configured):
    config, opts = configured
    sync(config, opts)
    quizzes.asked_courses()
    quizzes.quizzes[EXAM]['intro'] = 'Unreported'

    sync(config, replace(opts, full_sync=True))

    assert quizzes.asked_courses() == [[101, 202]]
    assert texts(workdir)['Exam'] == 'Unreported'


@pytest.mark.parametrize(
    'answer',
    [
        moodle_error('accessexception', 'Access control exception'),
        {'instances': [], 'warnings': [{'itemid': EXAM, 'warningcode': 'missingcallback'}]},
    ],
    ids=['refused', 'unknown quiz'],
)
def test_without_an_answer_about_changes_the_known_introduction_stays(quizzes, configured, answer):
    sync(*configured)
    quizzes.asked_courses()
    quizzes.site.ws[CHECK] = answer

    changes, _ = sync(*configured)
    assert quizzes.asked_courses() == [[202]]
    assert changed_files(changes) == []

    quizzes.add(101, 704, 'Second')
    sync(*configured)
    assert quizzes.asked_courses() == [[101, 202]]


def test_a_moodle_that_can_not_report_changes_is_asked_every_time(workdir, quizzes):
    answer = quizzes.site.ws['core_webservice_get_site_info']
    quizzes.site.ws['core_webservice_get_site_info'] = lambda form: {**answer(form), 'version': '2016052300'}
    configured = load_configured(workdir, quizzes.site, download_descriptions=True)
    sync(*configured)
    quizzes.quizzes[EXAM]['intro'] = 'Changed'

    sync(*configured)

    assert quizzes.asked_courses() == [[101, 202], [101, 202]]
    assert texts(workdir)['Exam'] == 'Changed'


REFUSALS = {
    'refused': moodle_error('servicenotavailable', 'Later'),
    'no object': [],
    'damaged list': {'quizzes': None},
    'damaged quiz': {'quizzes': [{'course': 101, 'coursemodule': EXAM, 'intro': 5}]},
}


@pytest.mark.parametrize('is_known', [True, False])
@pytest.mark.parametrize('refusal', REFUSALS.values(), ids=REFUSALS)
def test_a_refused_list_costs_only_the_quizzes_and_arrives_later(workdir, quizzes, configured, refusal, is_known):
    sync(*configured)
    if not is_known:
        execute(configured, 'DROP TABLE remembered_answers')
    page = {'id': 1, 'course': 202, 'coursemodule': 801, 'name': 'Page', 'intro': 'Hello'}
    quizzes.site.ws['mod_page_get_pages_by_courses'] = {'pages': [page]}
    quizzes.quizzes[EXAM]['intro'] = 'Changed'
    quizzes.site.report_change(EXAM, 'configuration')
    working, quizzes.site.ws[LIST] = quizzes.site.ws[LIST], refusal

    changes, _ = sync(*configured)
    assert {file.module_name for file in changed_files(changes)} == {'Page'}
    assert deleted_modules(configured) == set()

    quizzes.site.ws[LIST] = working
    sync(*configured)
    assert texts(workdir)['Exam'] == 'Changed'


def test_a_quiz_that_is_gone_does_not_move_while_the_list_is_refused(workdir, quizzes, configured):
    quizzes.add(101, 704, 'Off the page')
    quizzes.remove_from_page(101, 704)
    sync(*configured)
    folders = {path.parent for path in workdir.rglob('Quiz intro.md')}
    quizzes.remove(101, EXAM)
    quizzes.site.ws[LIST] = REFUSALS['refused']

    sync(*configured)

    assert deleted_modules(configured) == {EXAM}
    assert {path.parent for path in workdir.rglob('Quiz intro.md')} == folders


def test_a_known_attempt_is_read_although_the_list_is_refused(workdir, quizzes):
    site = quizzes.site
    site.ws['mod_quiz_get_user_attempts'] = lambda form: {
        'attempts': [attempt(5, 'finished')] if form['quizid'] == '1' else []
    }
    site.ws[REVIEW] = {'questions': [answered_question(site, 5, 'answer.pdf')]}
    site.ws[LIST] = REFUSALS['refused']
    configured = load_configured(workdir, site, download_quizzes=True)

    changes, _ = sync(*configured)

    assert 'answer.pdf' in {file.content_filename for file in changed_files(changes)}


def test_an_archive_of_an_older_version_is_asked_once_and_gets_nothing_again(quizzes, configured):
    sync(*configured)
    execute(configured, 'DROP TABLE remembered_answers')
    quizzes.asked_courses()

    changes, _ = sync(*configured)
    assert quizzes.asked_courses() == [[101, 202]]
    assert changed_files(changes) == []

    sync(*configured)
    assert quizzes.asked_courses() == [[202]]


DAMAGED_NOTES = ['{', '{}', '{"quizzes": [{}], "visible_ids": [701, 702], "includes_changes_until": 1}']


@pytest.mark.parametrize('note', DAMAGED_NOTES)
def test_a_damaged_note_is_replaced(quizzes, configured, note):
    sync(*configured)
    execute(configured, f"UPDATE remembered_answers SET answer = '{note}' WHERE module_id = 101")
    quizzes.asked_courses()

    changes, _ = sync(*configured)
    assert quizzes.asked_courses() == [[101, 202]]
    assert changed_files(changes) == []

    sync(*configured)
    assert quizzes.asked_courses() == [[202]]


def test_courses_without_an_exam_are_asked_in_one_call_and_nothing_is_remembered(workdir, quizzes, configured):
    quizzes.quizzes[EXAM]['hasquestions'] = 1
    sync(*configured)
    quizzes.asked_courses()
    quizzes.quizzes[EXAM]['intro'] = 'Unreported'
    quizzes.add(101, 704, 'In a hidden section')
    quizzes.remove_from_page(101, 704)

    sync(*configured)

    assert quizzes.site.calls_of(CHECK) == []
    assert quizzes.asked_courses() == [[101, 202]]
    assert texts(workdir)['Exam'] == 'Unreported'
    assert 'In a hidden section' in texts(workdir)
    assert execute(configured, 'SELECT * FROM remembered_answers') == []


def test_a_quiz_that_gets_the_exam_browser_is_listed_once_more_and_then_only_after_a_change(quizzes, configured):
    sync(*configured)
    quizzes.need_exam_browser(OTHER)
    quizzes.asked_courses()

    sync(*configured)
    sync(*configured)

    assert quizzes.asked_courses() == [[202]]


def test_a_course_whose_exam_no_longer_needs_the_browser_is_asked_every_time(quizzes, configured):
    sync(*configured)
    quizzes.quizzes[EXAM]['hasquestions'] = 1
    quizzes.site.report_change(EXAM, 'configuration')
    sync(*configured)
    quizzes.site.changes.clear()
    quizzes.asked_courses()

    sync(*configured)

    assert quizzes.asked_courses() == [[101, 202]]


@pytest.mark.parametrize('refusal', [REFUSALS['refused'], REFUSALS['damaged quiz']], ids=['refused', 'damaged quiz'])
def test_quizzes_off_the_course_page_stay_while_nothing_is_known_about_the_course(quizzes, configured, refusal):
    site = quizzes.site
    quizzes.quizzes[EXAM]['hasquestions'] = 1
    quizzes.remove_from_page(101, EXAM)
    site.ws['mod_quiz_get_user_attempts'] = lambda form: {
        'attempts': [attempt(5, 'finished')] if form['quizid'] == '1' else []
    }
    site.ws[REVIEW] = {'questions': [answered_question(site, 5, 'answer.pdf')]}
    sync(*configured)
    quizzes.remove_from_page(101, EXERCISE)
    working, site.ws[LIST] = site.ws[LIST], refusal

    sync(*configured)
    assert deleted_modules(configured) == {EXERCISE}

    site.ws[LIST] = working
    del quizzes.quizzes[EXERCISE]
    changes, _ = sync(*configured)
    assert changed_files(changes) == []


def test_a_quiz_that_closes_brings_a_note_and_gives_it_back(quizzes, configured):
    quizzes.quizzes[EXAM]['hasquestions'] = 1
    sync(*configured)
    del quizzes.quizzes[EXERCISE]['hasquestions']
    sync(*configured)
    quizzes.asked_courses()
    sync(*configured)
    assert quizzes.asked_courses() == [[202]]

    quizzes.quizzes[EXERCISE]['hasquestions'] = 1
    quizzes.site.report_change(EXERCISE, 'configuration')
    sync(*configured)
    quizzes.site.changes.clear()
    quizzes.asked_courses()
    sync(*configured)
    assert quizzes.asked_courses() == [[101, 202]]


def test_a_damaged_quiz_costs_only_its_course(workdir, quizzes, configured):
    quizzes.quizzes[OTHER]['intro'] = 5

    _, failed = sync(*configured)

    assert failed == []
    assert set(texts(workdir)) == {'Exam', 'Exercise'}


def test_a_new_quiz_brings_its_attempts_while_the_list_is_refused(quizzes, configured):
    site = quizzes.site
    site.ws[REVIEW] = {'questions': [answered_question(site, 5, 'answer.pdf')]}
    sync(*configured)
    quizzes.add(101, 704, 'Second')
    site.ws[LIST] = REFUSALS['refused']
    site.ws['mod_quiz_get_user_attempts'] = lambda form: {
        'attempts': [attempt(5, 'finished')] if form['quizid'] == '4' else []
    }

    changes, _ = sync(*configured)

    assert 'answer.pdf' in {file.content_filename for file in changed_files(changes)}


def fail(*_args):
    raise sqlite3.OperationalError('disk I/O error')


def test_an_answer_that_can_not_be_stored_is_still_used(workdir, quizzes, configured, monkeypatch):
    monkeypatch.setattr(AnswerStore, 'save', fail)

    _, failed = sync(*configured)

    assert failed == []
    assert set(texts(workdir)) == {'Exam', 'Exercise', 'Other'}


def test_nothing_is_asked_for_while_the_notes_can_not_be_read(workdir, quizzes, configured, monkeypatch):
    sync(*configured)
    quizzes.asked_courses()
    with monkeypatch.context() as patch:
        patch.setattr(AnswerStore, 'load', fail)
        changes, failed = sync(*configured)

    assert quizzes.asked_courses() == []
    assert changed_files(changes) == failed == []
    assert deleted_modules(configured) == set()
