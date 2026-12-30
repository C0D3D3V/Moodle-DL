"""If Moodle refuses a single call for a general reason, what the call would have listed does not count as deleted."""

import sqlite3
from contextlib import closing

import pytest

from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import moodle_error, section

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
    'crash of the server': {'exception': 'TypeError', 'message': 'Unsupported operand types'},
}
# What the student sees of the activities without the refused call
FILES_OF_CALLS = {
    REVIEW: {'Quiz (attempt 5 finished)', 'answer.pdf'},
    SUMMARY: {'Quiz (attempt 6 inprogress)'},
    SUBMISSIONS: {
        *('My text', 'mine.pdf', 'Their text', 'theirs.pdf', 'review.pdf', 'praise.png'),
        *('Feedback for the author', 'Assessment grade', 'Submission grade'),
    },
    ASSESSMENTS: {'Their text', 'theirs.pdf', 'review.pdf', 'praise.png', 'Feedback for the author'},
    SUBMISSION: {'Their text', 'theirs.pdf', 'review.pdf', 'praise.png', 'Feedback for the author'},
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
    attempts = [{'id': 5, 'state': 'finished', 'timemodified': 1}, {'id': 6, 'state': 'inprogress', 'timemodified': 1}]
    question = {'html': '<p>Question</p>', 'responsefileareas': [file('answer.pdf')]}
    praise = PICTURE.format('Good', file('praise.png')['fileurl'])
    fake_moodle.ws |= {
        'mod_quiz_get_quizzes_by_courses': {'quizzes': [quiz]},
        'mod_quiz_get_user_attempts': {'attempts': attempts},
        REVIEW: {'questions': [question]},
        SUMMARY: {'questions': [{'html': '<p>Open question</p>'}]},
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


@pytest.mark.parametrize(
    ('function', 'code'),
    [
        (REVIEW, 'noreview'),
        (REVIEW, 'nopermissions'),
        (SUMMARY, 'attempterror'),
        (SUBMISSIONS, 'notingroup'),
        (ASSESSMENTS, 'exampleneedassessed'),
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
