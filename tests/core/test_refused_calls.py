"""If Moodle refuses a single call for a general reason, what the call would have listed does not count as deleted."""

import logging
import sqlite3
from contextlib import closing
from pathlib import PureWindowsPath
from types import SimpleNamespace

import pytest

from moodle_dl.moodle.mods import common
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import moodle_error, section
from tests.fake_quiz import answered_question

PICTURE = '<p>{0}<img src="{1}"></p>'
REVIEW = 'mod_quiz_get_attempt_review'
SUMMARY = 'mod_quiz_get_attempt_summary'
SUBMISSIONS = 'mod_workshop_get_submissions'
ASSESSMENTS = 'mod_workshop_get_reviewer_assessments'
SUBMISSION = 'mod_workshop_get_submission'
GRADES = 'mod_workshop_get_grades'

GENERAL_REFUSALS = {
    'maintenance': moodle_error('sitemaintenance', 'Later'),
    'upgrade': moodle_error('upgraderunning', 'Later'),
    'closed function': moodle_error('accessexception', 'Access control exception'),
    'database': moodle_error('dmlreadexception', 'Error reading from database'),
    'access rule of a quiz': moodle_error('attempterror', 'Error trying to access attempt'),
    'crash of the server': {'exception': 'TypeError', 'message': 'Unsupported operand types'},
}
# What the student sees of the activities without the refused call
FILES_OF_CALLS = {
    REVIEW: {'Quiz (attempt 5 finished)', 'answer.pdf'},
    SUMMARY: {'Quiz (attempt 6 inprogress)', 'draft.pdf'},
    SUBMISSIONS: {'My text', 'mine.pdf'},
    ASSESSMENTS: {'Their text', 'theirs.pdf', 'review.pdf', 'praise.png', 'Feedback for the author'},
    SUBMISSION: {'Their text', 'theirs.pdf'},
    GRADES: {'Assessment grade', 'Submission grade'},
}


@pytest.fixture
def site(fake_moodle):
    def file(name):
        return {'filename': name, 'filepath': '/', 'fileurl': fake_moodle.add_file(f'71/mod_x/area/1/{name}', b'%PDF')}

    fake_moodle.add_course(
        101,
        'Analysis',
        [
            section(
                11,
                'Week 1',
                [
                    {'id': 701, 'name': 'Quiz', 'modname': 'quiz'},
                    {'id': 702, 'name': 'Workshop', 'modname': 'workshop'},
                ],
            )
        ],
    )
    quiz = {'id': 1, 'course': 101, 'coursemodule': 701, 'name': 'Quiz', 'intro': 'Read this'}
    workshop = {'id': 1, 'course': 101, 'coursemodule': 702, 'name': 'Workshop', 'intro': 'Hello'}
    attempts = [
        {'id': 5, 'state': 'finished', 'timemodified': 1},
        {'id': 6, 'state': 'inprogress', 'timemodified': 1, 'timecheckstate': None},
    ]
    question = answered_question(fake_moodle, 5, 'answer.pdf')
    praise = PICTURE.format('Good', file('praise.png')['fileurl'])
    fake_moodle.ws |= {
        'mod_quiz_get_quizzes_by_courses': {'quizzes': [quiz]},
        'mod_quiz_get_user_attempts': {'attempts': attempts},
        REVIEW: {'questions': [question]},
        SUMMARY: {'questions': [answered_question(fake_moodle, 6, 'draft.pdf')]},
        'mod_workshop_get_workshops_by_courses': {'workshops': [{**workshop, 'conclusion': 'Well done'}]},
        SUBMISSIONS: {
            'submissions': [{'id': 9, 'title': 'My text', 'content': 'Mine', 'contentfiles': [file('mine.pdf')]}]
        },
        ASSESSMENTS: {
            'assessments': [
                {'submissionid': 10, 'feedbackauthor': praise, 'feedbackattachmentfiles': [file('review.pdf')]}
            ]
        },
        SUBMISSION: {
            'submission': {'id': 10, 'title': 'Their text', 'content': 'Text', 'contentfiles': [file('theirs.pdf')]}
        },
        GRADES: {'assessmentlongstrgrade': '20 / 20', 'submissionlongstrgrade': '80 / 80'},
    }
    return fake_moodle


@pytest.fixture
def configured(workdir, site):
    return load_configured(workdir, site, download_quizzes=True, download_workshops=True, download_descriptions=True)


def names_in_archive(configured, *, deleted: bool) -> set[str]:
    with closing(sqlite3.connect(configured[1].path + '/moodle_state.db')) as database:
        rows = database.execute('SELECT content_filename FROM files WHERE deleted = ?', (deleted,)).fetchall()
    return {name for (name,) in rows}


@pytest.mark.parametrize('refusal', GENERAL_REFUSALS.values(), ids=GENERAL_REFUSALS)
@pytest.mark.parametrize('function', FILES_OF_CALLS)
def test_a_general_refusal_deletes_nothing(site, configured, function, refusal):
    sync(*configured)
    before = names_in_archive(configured, deleted=False)
    assert FILES_OF_CALLS[function] < before
    answer = site.ws[function]
    site.ws[function] = refusal

    changes, _ = sync(*configured)
    site.ws[function] = answer
    changes_later, _ = sync(*configured)

    assert changed_files(changes) == changed_files(changes_later) == []
    assert names_in_archive(configured, deleted=False) == before


@pytest.mark.parametrize('function', [SUBMISSIONS, ASSESSMENTS, SUBMISSION])
def test_a_refusal_deletes_no_file_in_a_subfolder_on_windows(site, configured, function, monkeypatch):
    windows_paths = SimpleNamespace(make_path=lambda *parts: str(PureWindowsPath(*parts)))
    monkeypatch.setattr(common, 'PT', windows_paths)
    own, foreign = site.ws[SUBMISSIONS]['submissions'][0], site.ws[SUBMISSION]['submission']
    for submission in (own, foreign):
        submission['contentfiles'][0]['filepath'] = '/sub/'
    sync(*configured)
    site.ws[function] = GENERAL_REFUSALS['closed function']

    sync(*configured)

    assert names_in_archive(configured, deleted=True) == set()


@pytest.mark.parametrize(
    ('function', 'code'),
    [
        (REVIEW, 'noreview'),
        (REVIEW, 'noreviewattempt'),
        (REVIEW, 'nopermissions'),
        (SUBMISSIONS, 'notingroup'),
        (ASSESSMENTS, 'exampleneedassessed'),
        (ASSESSMENTS, 'exampleneedsubmission'),
        (ASSESSMENTS, 'nopermissions'),
        (SUBMISSION, 'nopermissions'),
    ],
)
def test_what_a_teacher_hides_counts_as_deleted(site, configured, function, code):
    sync(*configured)
    site.ws[function] = moodle_error(code, 'You may not see this')

    sync(*configured)

    assert names_in_archive(configured, deleted=True) == FILES_OF_CALLS[function]


def test_a_text_that_was_removed_is_noticed_although_a_function_is_closed(site, configured):
    sync(*configured)
    for function in FILES_OF_CALLS:
        site.ws[function] = GENERAL_REFUSALS['closed function']
    site.ws['mod_workshop_get_workshops_by_courses']['workshops'][0]['conclusion'] = ''
    site.ws['mod_quiz_get_quizzes_by_courses']['quizzes'][0]['intro'] = ''

    sync(*configured)

    assert names_in_archive(configured, deleted=True) == {'Conclusion', 'Quiz intro'}


@pytest.mark.parametrize('restricted', [False, True])
def test_a_hidden_attempt_is_noticed_although_another_one_is_refused(workdir, site, restricted):
    configured = load_configured(workdir, site, download_quizzes=True, restricted_filenames=restricted)
    sync(*configured)
    (hidden,) = (name for name in names_in_archive(configured, deleted=False) if 'finished' in name)
    site.ws['mod_quiz_get_user_attempts']['attempts'][1]['state'] = 'finished'
    site.ws[REVIEW] = lambda form: moodle_error('noreview' if form['attemptid'] == '5' else 'accessexception', 'No')

    sync(*configured)

    assert names_in_archive(configured, deleted=True) == {hidden, 'answer.pdf'}


def test_a_page_whose_shortened_name_lacks_the_attempt_stays(site, configured):
    site.ws['mod_quiz_get_quizzes_by_courses']['quizzes'][0]['name'] = 'Long ' * 60
    sync(*configured)
    site.ws[REVIEW] = GENERAL_REFUSALS['closed function']

    sync(*configured)

    assert names_in_archive(configured, deleted=True) == set()


@pytest.mark.parametrize('function', [SUBMISSION, GRADES])
def test_the_removed_own_submission_is_noticed_although_another_call_is_refused(site, configured, function):
    sync(*configured)
    site.ws[SUBMISSIONS] = {'submissions': []}
    site.ws[function] = GENERAL_REFUSALS['closed function']

    sync(*configured)

    assert names_in_archive(configured, deleted=True) == {'My text', 'mine.pdf'}


def test_a_file_removed_from_the_own_submission_is_noticed_although_the_assessments_are_refused(site, configured):
    sync(*configured)
    site.ws[SUBMISSIONS]['submissions'][0]['contentfiles'] = []
    site.ws[ASSESSMENTS] = GENERAL_REFUSALS['closed function']

    sync(*configured)

    assert names_in_archive(configured, deleted=True) == {'mine.pdf'}


@pytest.mark.parametrize('was_deleted', [False, True], ids=['never saved', 'counted as deleted'])
@pytest.mark.parametrize('function', [SUBMISSIONS, SUBMISSION])
def test_what_older_versions_left_out_arrives_once_as_new(site, configured, function, was_deleted):
    everything = FILES_OF_CALLS[ASSESSMENTS] | FILES_OF_CALLS[GRADES]
    expected = everything - (FILES_OF_CALLS[SUBMISSION] if function == SUBMISSION else set())
    answers = {name: site.ws[name] for name in (ASSESSMENTS, GRADES)}
    if was_deleted:
        sync(*configured)
        # A picture from a text that is still on the disk is not downloaded again.
        expected -= {'praise.png'}
    site.ws |= {function: moodle_error('notingroup', 'No'), ASSESSMENTS: {'assessments': []}, GRADES: {}}
    sync(*configured)
    site.ws |= answers

    changes, failed = sync(*configured)
    downloads = list(site.downloads)
    later_changes, _ = sync(*configured)

    assert failed == []
    assert {file.content_filename for file in changed_files(changes)} == expected
    assert not any(file.modified or file.deleted for file in changed_files(changes))
    assert changed_files(later_changes) == []
    assert site.downloads == downloads


@pytest.mark.parametrize('function', FILES_OF_CALLS)
def test_each_refusal_is_logged_once_with_its_activity(site, configured, function, caplog):
    caplog.set_level(logging.DEBUG)
    site.ws[function] = moodle_error('nopermissions', 'You may not see this')

    sync(*configured)

    activity = "quiz 'Quiz'" if 'quiz' in function else "workshop 'Workshop'"
    assert caplog.text.count(f'Moodle refused a part of the {activity}: ') == 1
