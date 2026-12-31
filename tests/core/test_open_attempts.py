"""The option for open quiz attempts. Reading one can hand it in, so each reason not to read it has a test."""

import time
from pathlib import Path

import pytest

import moodle_dl
from moodle_dl.moodle import open_attempts
from moodle_dl.moodle.open_attempts import find_reason_against_reading
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import moodle_error, section
from tests.fake_quiz import REVIEW, SUMMARY, add_quiz, answered_question, attempt

QUIZ_LIST = 'mod_quiz_get_quizzes_by_courses'
ATTEMPT_LIST = 'mod_quiz_get_user_attempts'
WANTED = {'download_quizzes': True, 'download_open_quiz_attempts': True}
NOW = 1_800_000_000
HOUR = 3600
MISSING = '(missing)'


def reason(quiz=None, server_time=NOW, **attempt_fields):
    "By default the attempt ends in two hours, because the quiz closes then."
    end = NOW + 2 * HOUR
    entries = (
        {'hasquestions': 1, 'timeclose': end, 'timelimit': 0, **(quiz or {})},
        attempt(3, 'inprogress') | {'timestart': NOW - HOUR, 'timecheckstate': end} | attempt_fields,
    )
    return find_reason_against_reading(
        *({key: value for key, value in entry.items() if value != MISSING} for entry in entries), server_time
    )


@pytest.mark.parametrize(
    ('quiz', 'attempt_fields'),
    [
        ({}, {}),
        ({'timeclose': 0, 'timelimit': 3 * HOUR}, {}),
        ({'timeclose': NOW + 9 * HOUR, 'timelimit': 3 * HOUR}, {}),
        ({'timeclose': 0}, {'timecheckstate': None}),
        ({'timeclose': NOW + 601}, {'timecheckstate': NOW + 601}),
    ],
    ids=['closing time', 'time limit', 'the earlier of both', 'no end at all', 'just enough time'],
)
def test_an_attempt_with_time_left_can_be_read(quiz, attempt_fields):
    assert reason(quiz, **attempt_fields) is None


@pytest.mark.parametrize('state', ['overdue', 'finished', 'abandoned', 'submitted', 'notstarted', None, MISSING])
def test_only_an_attempt_in_progress_can_be_read(state):
    assert reason(state=state) == 'it is not in progress'


@pytest.mark.parametrize('value', [0, None, '1', MISSING], ids=str)
def test_a_quiz_that_moodle_does_not_open_is_not_read(value):
    assert reason({'hasquestions': value}) == 'Moodle does not let the student into the quiz'


def test_without_the_time_of_the_server_nothing_is_read():
    assert reason(server_time=None) == 'the server does not say its time'


@pytest.mark.parametrize('value', [None, -1, True, 1.5, str(NOW), MISSING], ids=str)
@pytest.mark.parametrize('field', ['timeclose', 'timelimit', 'timestart'])
def test_a_missing_or_odd_time_means_no(field, value):
    odd = {field: value}

    assert (reason(**odd) if field == 'timestart' else reason(odd)) == 'a time is missing or odd'


def test_an_attempt_that_never_started_is_odd():
    assert reason(timestart=0) == 'a time is missing or odd'


@pytest.mark.parametrize(
    ('quiz', 'timecheckstate'),
    [
        ({}, None),
        ({}, NOW + 9 * HOUR),
        ({}, 0),
        ({}, str(NOW + 2 * HOUR)),
        ({}, MISSING),
        ({'timeclose': 0}, NOW + 9 * HOUR),
        ({'timeclose': 0}, 0),
        ({'timeclose': 0}, MISSING),
        ({'timeclose': NOW - HOUR}, NOW + 9 * HOUR),
    ],
    ids=str,
)
def test_two_ends_that_differ_mean_no(quiz, timecheckstate):
    assert reason(quiz, timecheckstate=timecheckstate) == 'Moodle names different ends'


@pytest.mark.parametrize('seconds_left', [600, 1, 0, -HOUR])
@pytest.mark.parametrize('has_time_limit', [True, False])
def test_an_attempt_that_is_over_or_nearly_over_is_not_read(seconds_left, has_time_limit):
    end = NOW + seconds_left
    quiz = {'timeclose': 0, 'timelimit': seconds_left + 2 * HOUR} if has_time_limit else {'timeclose': end}

    found = reason(quiz, timecheckstate=end, timestart=NOW - 2 * HOUR)

    assert found == 'its time is over or nearly over'


@pytest.fixture
def site(fake_moodle):
    "The attempt 3 is open and has no end."
    fake_moodle.add_course(101, 'Algebra', [section(11, 'Week 1', [{'id': 602, 'name': 'Quiz', 'modname': 'quiz'}])])
    add_quiz(fake_moodle, attempt(2, 'finished'), attempt(3, 'inprogress'))
    fake_moodle.ws[REVIEW] = lambda form: {
        'questions': [answered_question(fake_moodle, int(form['attemptid']), 'solution.pdf')]
    }
    fake_moodle.ws[SUMMARY] = fake_moodle.ws[REVIEW]
    return fake_moodle


def saved_files(workdir) -> set[str]:
    folder = workdir / 'Algebra' / 'Week 1' / 'Quiz'
    return {path.relative_to(folder).as_posix() for path in folder.rglob('*') if path.is_file()}


def sync_and_get_read_attempts(workdir, site, **options) -> list[str]:
    _, failed = sync(*load_configured(workdir, site, **options))
    assert failed == []
    return [call['attemptid'] for call in site.calls_of(SUMMARY)]


def test_an_open_attempt_arrives_with_its_files(workdir, site):
    assert sync_and_get_read_attempts(workdir, site, **WANTED) == ['3']

    assert saved_files(workdir) == {
        'Quiz (attempt 2 finished).html',
        'Quiz (attempt 3 inprogress).html',
        'attempt 2/question 1/solution.pdf',
        'attempt 3/question 1/solution.pdf',
    }


@pytest.mark.parametrize('odd', ['true', 1, None, [True]], ids=str)
def test_only_true_switches_the_option_on(workdir, site, odd):
    for options in (
        {'download_quizzes': True, 'download_open_quiz_attempts': odd},
        {**WANTED, 'options_of_courses': {'101': {'download_open_quiz_attempts': odd}}},
    ):
        assert sync_and_get_read_attempts(workdir, site, **options) == []


@pytest.mark.parametrize(
    'options',
    [
        {},
        {'download_quizzes': True},
        {'download_open_quiz_attempts': True},
        {'options_of_courses': {'101': {'download_open_quiz_attempts': True}}},
    ],
    ids=['default', 'config of an older version', 'without quizzes', 'without quizzes, one course'],
)
def test_without_the_option_and_quizzes_no_open_attempt_is_read(workdir, site, options):
    assert sync_and_get_read_attempts(workdir, site, **options) == []


@pytest.mark.parametrize('for_all', [True, False])
@pytest.mark.parametrize('for_the_course', [True, False, None])
def test_a_course_wins_over_the_choice_for_all(workdir, site, for_all, for_the_course):
    own = {} if for_the_course is None else {'download_open_quiz_attempts': for_the_course}
    is_wanted = for_all if for_the_course is None else for_the_course

    read = sync_and_get_read_attempts(
        workdir,
        site,
        download_quizzes=True,
        download_open_quiz_attempts=for_all,
        options_of_courses={'101': {'create_directory_structure': True, **own}},
    )

    assert read == (['3'] if is_wanted else [])


def test_both_lists_are_read_again_right_before_the_call(workdir, site):
    # The calls for another attempt can come in between.
    add_quiz(site, attempt(3, 'inprogress'))

    sync_and_get_read_attempts(workdir, site, **WANTED)

    functions = [call['wsfunction'] for call in site.calls]
    position = functions.index(SUMMARY)
    assert functions[position - 2 : position] == [QUIZ_LIST, ATTEMPT_LIST]


@pytest.mark.parametrize('changed', ['quiz', 'attempt'])
def test_an_end_that_a_teacher_sets_after_the_first_list_is_seen(workdir, site, changed):
    over = int(time.time()) - HOUR
    lists = {name: site.ws[name] for name in (QUIZ_LIST, ATTEMPT_LIST)}

    def set_end_after_the_first_list(_form):
        if len(site.calls_of(ATTEMPT_LIST)) == 1:
            attempts = [attempt(2, 'finished'), attempt(3, 'inprogress', timecheckstate=over)]
            if changed == 'quiz':
                site.ws[QUIZ_LIST] = {'quizzes': [{**lists[QUIZ_LIST]['quizzes'][0], 'timeclose': over}]}
            else:
                site.ws[ATTEMPT_LIST] = {'attempts': attempts}
        return lists[ATTEMPT_LIST]

    site.ws[ATTEMPT_LIST] = set_end_after_the_first_list

    assert sync_and_get_read_attempts(workdir, site, **WANTED) == []


def test_a_course_with_a_quiz_that_can_not_be_opened_is_left_out(workdir, site):
    quizzes = site.ws[QUIZ_LIST]['quizzes']
    exam = {**quizzes[0], 'id': 9, 'coursemodule': 603, 'name': 'Exam'}
    del exam['hasquestions']
    quizzes.append(exam)
    site.course_contents[101][0]['modules'].append({'id': 603, 'name': 'Exam', 'modname': 'quiz'})

    assert sync_and_get_read_attempts(workdir, site, **WANTED) == []
    # Each further list would log a refused access.
    assert len(site.calls_of(QUIZ_LIST)) == 1


@pytest.mark.parametrize('seconds', [(61, 61), (0, 61), (0, -1)], ids=['busy', 'asleep', 'clock was set back'])
def test_after_a_long_wait_the_lists_are_read_again(workdir, site, monkeypatch, seconds):
    "The first clock stands still while the computer sleeps."
    # Each look reads the clocks when the lists arrived and when the call is sent.
    readings = iter([(1000, 1000), (1000 + seconds[0], 1000 + seconds[1]), (2000, 2000), (2000, 2000)])
    monkeypatch.setattr(open_attempts._WaitingTime, '_read_clocks', lambda *_: next(readings))

    assert sync_and_get_read_attempts(workdir, site, **WANTED) == ['3']
    # The first list of the run, and two looks
    assert len(site.calls_of(QUIZ_LIST)) == 3


def test_an_attempt_that_always_waits_too_long_is_not_read(workdir, site, monkeypatch):
    monkeypatch.setattr(open_attempts, '_LONGEST_WAIT_SECONDS', -1)

    assert sync_and_get_read_attempts(workdir, site, **WANTED) == []
    assert 'Quiz (attempt 2 finished).html' in saved_files(workdir)


@pytest.mark.parametrize(
    'answer',
    [
        moodle_error('ex_unabletolock', 'Busy'),
        moodle_error('attempterror', 'Not now'),
        {'questions': None},
        'no object',
    ],
    ids=['busy', 'refused', 'damaged', 'text'],
)
def test_a_failed_call_is_not_repeated_and_keeps_what_is_saved(workdir, site, answer):
    sync_and_get_read_attempts(workdir, site, **WANTED)
    files = saved_files(workdir)
    site.calls.clear()
    site.ws[SUMMARY] = answer

    assert sync_and_get_read_attempts(workdir, site, **WANTED) == ['3']
    assert saved_files(workdir) == files


def test_a_changed_answer_keeps_the_page_before(workdir, site):
    configured = load_configured(workdir, site, **WANTED)
    sync(*configured)
    assert changed_files(sync(*configured)[0]) == []
    add_quiz(site, attempt(2, 'finished'), attempt(3, 'inprogress', timemodified=1_790_000_900))

    changes, _ = sync(*configured)

    assert [file.content_filename for file in changed_files(changes)] == ['Quiz (attempt 3 inprogress)']
    assert 'Quiz (attempt 3 inprogress)_old.html' in saved_files(workdir)


@pytest.mark.parametrize('state', ['finished', 'abandoned'])
def test_the_page_follows_the_attempt_to_its_end_and_back(workdir, site, state):
    "A teacher can open an attempt again that was never handed in."
    configured = load_configured(workdir, site, **WANTED)
    sync(*configured)

    for number, next_state in enumerate((state, 'inprogress'), 1):
        add_quiz(site, attempt(2, 'finished'), attempt(3, next_state, timemodified=1_790_000_000 + number))
        changes, _ = sync(*configured)
        pages = [file for file in changed_files(changes) if file.content_type == 'html']
        assert [(page.content_filename, page.modified, page.deleted) for page in pages] == [
            (f'Quiz (attempt 3 {next_state})', True, False)
        ]


def test_only_one_module_can_read_an_open_attempt():
    package = Path(moodle_dl.__file__).parent

    callers = {path.name for path in package.rglob('*.py') if f"'{SUMMARY}'" in path.read_text(encoding='utf-8')}

    assert callers == {'open_attempts.py'}
