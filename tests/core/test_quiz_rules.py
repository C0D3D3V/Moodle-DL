"""
The option for open quiz attempts in a course with a quiz that the student can not open. The fake site logs "access
prevented" as Moodle 4.5 does (quizaccess_seb): once for each exam in a list of quizzes, and twice for a question about
its rules.
"""

import json
import sqlite3
import threading
from contextlib import closing
from dataclasses import replace

import pytest
from werkzeug import Response

from moodle_dl.answer_store import AnswerStore
from moodle_dl.moodle.request_helper import RequestHelper
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import moodle_error, section
from tests.fake_quiz import RULES, SUMMARY, attempt

LIST = 'mod_quiz_get_quizzes_by_courses'
UPDATES = 'core_course_check_updates'
WANTED = {'download_quizzes': True, 'download_open_quiz_attempts': True}
OPEN, EXAM, SECOND_EXAM, OTHER = 701, 702, 703, 704
HOUR = 3600
DATE, EXAM_BROWSER, NETWORK = 'quizaccess_openclosedate', 'quizaccess_seb', 'quizaccess_ipaddress'
PLUGIN = 'quizaccess_of_a_plugin'


class SiteWithRules:
    "The quiz OPEN has the open attempt 3 without an end. All quizzes are in the course 101."

    def __init__(self, fake_moodle):
        self.fake = fake_moodle
        self.now = 1_800_000_000
        self.entries = 0
        # By default Moodle offers the download, and then its answer about an exam is an error.
        self.has_a_button_for_the_exam_browser = True
        self.quizzes = {}
        fake_moodle.add_course(101, 'Analysis', [section(11, 'Week 1', [])])
        fake_moodle.ws[LIST] = self._list
        fake_moodle.ws[RULES] = self._rules
        fake_moodle.ws['mod_quiz_get_user_attempts'] = lambda form: {
            'attempts': [attempt(3, 'inprogress')] if form['quizid'] == str(OPEN) else []
        }
        fake_moodle.ws[SUMMARY] = {'questions': []}
        self.add(OPEN)

    def add(self, quiz_id, *rules, **fields):
        self.quizzes[quiz_id] = {'rules': [DATE, *rules], 'timeopen': 0, 'timeclose': 0, **fields}
        self.fake.course_contents[101][0]['modules'].append(
            {'id': quiz_id, 'name': f'Quiz {quiz_id}', 'modname': 'quiz', 'instance': quiz_id}
        )

    def change(self, quiz_id, **fields):
        "As the form of the quiz does it. A change that is not older than a minute would be seen by the next scan too."
        self.quizzes[quiz_id].update(fields)
        self.fake.changes[quiz_id] = {'configuration': self.now}
        self.pass_time(120)

    def pass_time(self, seconds):
        self.now += seconds

    def _is_blocked(self, quiz):
        is_open = quiz['timeopen'] <= self.now and (quiz['timeclose'] == 0 or self.now <= quiz['timeclose'])
        return not is_open or bool({EXAM_BROWSER, NETWORK}.intersection(quiz['rules']))

    def _list(self, _form):
        self.entries += sum(EXAM_BROWSER in quiz['rules'] for quiz in self.quizzes.values())
        return {
            'quizzes': [
                {
                    'id': quiz_id,
                    'course': 101,
                    'coursemodule': quiz_id,
                    'name': f'Quiz {quiz_id}',
                    'intro': '',
                    'timeopen': quiz['timeopen'],
                    'timeclose': quiz['timeclose'],
                    'timelimit': 0,
                    **({} if self._is_blocked(quiz) else {'hasquestions': 1}),
                }
                for quiz_id, quiz in self.quizzes.items()
            ]
        }

    def _rules(self, form):
        rules = self.quizzes[int(form['quizid'])]['rules']
        if EXAM_BROWSER in rules:
            self.entries += 2
            if self.has_a_button_for_the_exam_browser:
                return moodle_error('invalidresponse', 'Invalid response value detected')
        return {'activerulenames': rules, 'preventaccessreasons': [], 'warnings': []}


class Scans:
    def __init__(self, workdir, site):
        self.workdir = workdir
        self.site = site

    def run(self, full_sync=False, **options):
        "@return: Whether the open attempt was read, and how many entries the scan caused in the log of Moodle"
        self.site.fake.calls.clear()
        self.site.entries = 0
        config, opts = load_configured(self.workdir, self.site.fake, **{**WANTED, **options})
        self.changes, failed = sync(config, replace(opts, full_sync=full_sync))
        assert failed == []
        return bool(self.site.fake.calls_of(SUMMARY)), self.site.entries

    def asked_quizzes(self):
        return [int(call['quizid']) for call in self.site.fake.calls_of(RULES)]


@pytest.fixture
def site(fake_moodle, monkeypatch):
    site = SiteWithRules(fake_moodle)
    monkeypatch.setattr(RequestHelper, '_parse_server_time', staticmethod(lambda _header: site.now))
    return site


@pytest.fixture
def scans(workdir, site):
    return Scans(workdir, site)


BLOCKED_WITHOUT_AN_ENTRY = {
    'closed': ((), {'timeclose': 1_700_000_000}),
    'not open yet': ((), {'timeopen': 1_900_000_000}),
    'another network': ((NETWORK,), {}),
    'closed, with a password and a time limit': (
        ('quizaccess_password', 'quizaccess_timelimit'),
        {'timeclose': 1_700_000_000},
    ),
}


@pytest.mark.parametrize(('rules', 'fields'), BLOCKED_WITHOUT_AN_ENTRY.values(), ids=BLOCKED_WITHOUT_AN_ENTRY.keys())
def test_a_blocked_quiz_whose_rules_log_nothing_leaves_the_course_readable(site, scans, rules, fields):
    site.add(OTHER, *rules, **fields)

    assert scans.run() == (True, 0)
    assert OTHER in scans.asked_quizzes()
    site.pass_time(HOUR)
    assert scans.run() == (True, 0)
    assert OTHER not in scans.asked_quizzes()


def test_an_exam_leaves_the_course_out_and_is_asked_only_once_after_each_change(site, scans):
    site.add(EXAM, EXAM_BROWSER)

    assert scans.run() == (False, 3)
    for _ in range(3):
        site.pass_time(HOUR)
        assert scans.run() == (False, 0)

    site.change(EXAM, timeclose=1_900_000_000)
    assert scans.run() == (False, 3)
    site.pass_time(HOUR)
    assert scans.run() == (False, 0)

    site.change(OPEN)
    assert scans.run() == (False, 1)


def test_an_exam_whose_rules_moodle_names_is_treated_the_same(site, scans):
    site.has_a_button_for_the_exam_browser = False
    site.add(EXAM, EXAM_BROWSER)

    assert scans.run() == (False, 3)
    site.pass_time(HOUR)
    assert scans.run() == (False, 0)
    assert scans.run(full_sync=True) == (False, 1)


def test_after_the_first_exam_no_other_quiz_is_asked(site, scans):
    site.add(EXAM, EXAM_BROWSER)
    site.add(SECOND_EXAM, EXAM_BROWSER)
    site.add(OTHER, timeclose=1_700_000_000)

    assert scans.run() == (False, 4)
    assert scans.asked_quizzes() == [EXAM]


def test_an_exam_that_is_also_closed_counts_as_an_exam(site, scans):
    site.add(EXAM, EXAM_BROWSER, timeclose=1_700_000_000)

    assert scans.run() == (False, 3)


def test_a_closed_quiz_that_becomes_an_exam_is_noticed(site, scans):
    site.add(OTHER, timeclose=1_700_000_000)
    assert scans.run() == (True, 0)
    site.pass_time(HOUR)
    assert scans.run() == (True, 0)

    site.pass_time(HOUR)
    site.change(OTHER, rules=[DATE, EXAM_BROWSER])

    assert scans.run() == (False, 3)
    site.pass_time(HOUR)
    assert scans.run() == (False, 0)


def test_a_change_during_a_slow_scan_is_noticed_later(site, scans):
    "The rules are older than the list if a scan uses them again."
    site.add(OTHER, timeclose=1_700_000_000)
    scans.run()
    site.pass_time(HOUR)
    get_list = site.fake.ws[LIST]

    def answer_slowly(form):
        site.fake.ws[LIST] = get_list
        site.change(OTHER, rules=[DATE, EXAM_BROWSER])
        site.pass_time(300)
        return get_list(form)

    site.fake.ws[LIST] = answer_slowly
    scans.run()

    scans.run()
    assert OTHER in scans.asked_quizzes()
    site.pass_time(HOUR)
    assert scans.run() == (False, 0)


def test_an_exam_that_no_longer_needs_the_browser_makes_the_course_readable(site, scans):
    site.add(EXAM, EXAM_BROWSER)
    scans.run()
    site.pass_time(HOUR)

    site.change(EXAM, rules=[DATE])

    assert scans.run() == (True, 0)


def test_a_quiz_that_opens_by_its_date_is_read_without_a_change(site, scans):
    site.quizzes[OPEN]['timeopen'] = site.now + HOUR
    assert scans.run() == (False, 0)

    site.pass_time(2 * HOUR)

    assert scans.run() == (True, 0)


def test_extra_time_for_one_student_is_seen_although_moodle_reports_no_change(site, scans):
    site.quizzes[OPEN]['timeclose'] = site.now - HOUR
    assert scans.run() == (False, 0)

    site.quizzes[OPEN]['timeclose'] = 0

    assert scans.run() == (True, 0)


def test_the_opening_of_another_quiz_costs_no_entry_beside_an_exam(site, scans):
    site.add(EXAM, EXAM_BROWSER, timeopen=site.now + HOUR)
    site.add(OTHER, timeopen=site.now + HOUR)
    scans.run()

    site.pass_time(2 * HOUR)

    assert scans.run() == (False, 0)


def test_a_quiz_with_a_rule_of_a_plugin_leaves_the_course_out_until_it_opens(site, scans):
    site.add(OTHER, PLUGIN, timeopen=site.now + 2 * HOUR)
    assert scans.run() == (False, 0)
    assert scans.asked_quizzes() == [OTHER]

    site.pass_time(HOUR)
    assert scans.run() == (False, 0)
    assert scans.asked_quizzes() == site.fake.calls_of(LIST) == []

    site.pass_time(2 * HOUR)
    assert scans.run() == (True, 0)


def test_a_quiz_that_stays_blocked_by_a_plugin_is_listed_once_after_its_opening(site, scans):
    site.add(OTHER, PLUGIN, NETWORK, timeopen=site.now + HOUR)
    scans.run()
    site.pass_time(2 * HOUR)

    assert scans.run() == (False, 0)
    assert len(site.fake.calls_of(LIST)) == 1
    site.pass_time(HOUR)
    scans.run()
    assert site.fake.calls_of(LIST) == []


ODD_ANSWERS = {
    'refused': moodle_error('accessexception', 'No'),
    'no object': [],
    'without the rules': {'warnings': []},
    'no list': {'activerulenames': 'quizaccess_openclosedate'},
    'odd rule': {'activerulenames': [['quizaccess_openclosedate']]},
    'no rule': {'activerulenames': []},
}


@pytest.mark.parametrize('answer', ODD_ANSWERS.values(), ids=ODD_ANSWERS.keys())
def test_without_a_usable_answer_the_course_is_left_out_and_not_asked_again(site, scans, answer):
    site.add(OTHER, timeclose=1_700_000_000)
    good_answer, site.fake.ws[RULES] = site.fake.ws[RULES], answer

    assert scans.run()[0] is False
    site.pass_time(HOUR)
    assert scans.run()[0] is False
    assert scans.asked_quizzes() == []

    site.fake.ws[RULES] = good_answer
    assert scans.run(full_sync=True) == (True, 0)


FAILURES = {
    'error of the server': lambda: Response('Fatal error', status=500),
    'overloaded server': lambda: Response('Try later', status=503),
    'no JSON': lambda: Response('<html>Blocked</html>', content_type='text/html'),
    'damaged JSON': lambda: Response('Notice: {', content_type='application/json'),
    'busy': lambda: moodle_error('ex_unabletolock', 'Try later'),
}


@pytest.fixture(params=FAILURES.values(), ids=FAILURES.keys())
def failure(request):
    return request.param


def fail_after_the_entries(site, failure):
    "@return: What answers again"
    answer = site.fake.ws[RULES]

    def fail(form):
        answer(form)
        return failure()

    site.fake.ws[RULES] = fail
    return answer


def test_a_failed_question_is_repeated_once_a_day(site, scans, failure):
    site.add(EXAM, EXAM_BROWSER)
    fail_after_the_entries(site, failure)

    assert scans.run() == (False, 3)
    for _ in range(2):
        for _ in range(3):
            site.pass_time(HOUR)
            assert scans.run() == (False, 0)
        site.pass_time(21 * HOUR)
        assert scans.run() == (False, 2)
    site.pass_time(HOUR)
    assert scans.run(full_sync=True) == (False, 1)


def test_a_failed_question_is_repeated_after_a_change_of_the_course(site, scans, failure):
    site.add(EXAM, EXAM_BROWSER)
    fail_after_the_entries(site, failure)
    scans.run()
    site.pass_time(HOUR)

    site.change(OPEN)

    assert scans.run() == (False, 3)
    site.pass_time(HOUR)
    assert scans.run() == (False, 0)


def test_a_question_that_failed_once_does_not_switch_the_option_off_for_good(site, scans, failure):
    site.add(OTHER, timeclose=1_700_000_000)
    good_answer = fail_after_the_entries(site, failure)
    assert scans.run() == (False, 0)
    site.fake.ws[RULES] = good_answer

    site.pass_time(23 * HOUR)
    assert scans.run() == (False, 0)
    assert scans.asked_quizzes() == []
    site.pass_time(HOUR)
    assert scans.run() == (True, 0)


def test_a_failed_question_is_not_repeated_when_the_quiz_opens_by_its_date(site, scans, failure):
    site.add(EXAM, EXAM_BROWSER, timeopen=site.now + HOUR)
    fail_after_the_entries(site, failure)
    scans.run()

    site.pass_time(2 * HOUR)

    assert scans.run() == (False, 0)


def test_a_clock_of_the_server_that_was_wrong_does_not_switch_the_option_off_for_good(site, scans, failure):
    site.add(OTHER, timeclose=1_700_000_000)
    right_time, site.now = site.now, site.now + 1000 * 24 * HOUR
    good_answer = fail_after_the_entries(site, failure)
    scans.run()

    site.fake.ws[RULES], site.now = good_answer, right_time

    assert scans.run() == (True, 0)


def test_without_a_time_of_the_server_no_rules_are_asked(site, scans, monkeypatch):
    "No attempt can be read then, and a change would count as new in each scan of a day."
    monkeypatch.setattr(RequestHelper, '_parse_server_time', staticmethod(lambda _header: None))
    site.add(EXAM, EXAM_BROWSER)

    assert scans.run() == (False, 1)
    for _ in range(2):
        assert scans.run() == (False, 0)
        assert scans.asked_quizzes() == []


def test_the_rules_of_several_courses_are_asked_at_the_same_time(site, scans):
    second_course, second_quiz = 102, 802
    site.add(OTHER, timeclose=1_700_000_000)
    site.fake.add_course(
        second_course,
        'Algebra',
        [section(12, 'Week 1', [{'id': second_quiz, 'name': 'Quiz', 'modname': 'quiz', 'instance': second_quiz}])],
    )
    get_list = site.fake.ws[LIST]
    closed_quiz = {'id': second_quiz, 'course': second_course, 'coursemodule': second_quiz, 'name': 'Quiz'}
    site.fake.ws[LIST] = lambda form: {'quizzes': [*get_list(form)['quizzes'], closed_quiz]}
    both_are_asked = threading.Barrier(2)

    def answer_when_both_are_asked(form):
        if form['quizid'] in (str(OTHER), str(second_quiz)):
            # Without the other question it breaks, and the course would be left out.
            both_are_asked.wait(timeout=20)
        return {'activerulenames': [DATE]}

    site.fake.ws[RULES] = answer_when_both_are_asked

    assert scans.run() == (True, 0)
    assert not both_are_asked.broken


def test_an_exam_behind_a_quiz_with_a_plugin_is_asked_when_that_quiz_opens(site, scans):
    site.add(OTHER, PLUGIN, timeopen=site.now + HOUR)
    site.add(EXAM, EXAM_BROWSER)
    assert scans.run() == (False, 1)
    site.pass_time(2 * HOUR)

    assert scans.run() == (False, 3)
    site.pass_time(HOUR)
    assert scans.run() == (False, 0)


def test_a_full_scan_does_not_ask_about_a_known_exam_again(site, scans):
    site.add(EXAM, EXAM_BROWSER)
    scans.run()
    site.pass_time(HOUR)

    assert scans.run(full_sync=True) == (False, 1)
    assert scans.asked_quizzes() == []


@pytest.mark.parametrize('rules', [[DATE], [DATE, EXAM_BROWSER]], ids=['closed', 'exam'])
def test_while_moodle_does_not_report_changes_the_course_is_left_out(site, scans, rules):
    "Nobody knows whether the closed quiz has become an exam."
    site.add(OTHER)
    site.quizzes[OTHER].update(rules=rules, timeclose=1_700_000_000)
    scans.run()
    site.pass_time(HOUR)
    good_answer, site.fake.ws[UPDATES] = site.fake.ws[UPDATES], moodle_error('accessexception', 'No')

    assert scans.run() == (False, 0)
    assert scans.asked_quizzes() == site.fake.calls_of(LIST) == []

    site.fake.ws[UPDATES] = good_answer
    assert scans.run() == (EXAM_BROWSER not in rules, 0)
    assert scans.asked_quizzes() == ([] if EXAM_BROWSER in rules else [OPEN])


def test_nothing_is_asked_while_the_notes_can_not_be_read(site, scans, monkeypatch):
    def fail(*_args):
        raise sqlite3.OperationalError('disk I/O error')

    site.add(EXAM, EXAM_BROWSER)
    scans.run()
    with monkeypatch.context() as patch:
        patch.setattr(AnswerStore, 'load', fail)
        assert scans.run() == (False, 0)
        scans.run(full_sync=True)
        assert scans.asked_quizzes() == []


@pytest.mark.parametrize('damage', ['[{}]', '5', '[{"coursemodule": 704, "names": 1}]'])
def test_damaged_rules_are_asked_again(workdir, site, scans, damage):
    site.add(OTHER, timeclose=1_700_000_000)
    scans.run()
    site.pass_time(HOUR)
    with closing(sqlite3.connect(workdir / 'moodle_state.db')) as database, database:
        [(note,)] = database.execute('SELECT answer FROM remembered_answers').fetchall()
        damaged = json.dumps({**json.loads(note), 'rules': json.loads(damage)})
        database.execute('UPDATE remembered_answers SET answer = ?', (damaged,))

    assert scans.run() == (True, 0)
    assert OTHER in scans.asked_quizzes()


def test_who_switches_the_option_on_later_costs_the_exam_only_the_question(site, scans):
    site.add(EXAM, EXAM_BROWSER)
    assert scans.run(download_open_quiz_attempts=False) == (False, 1)
    site.pass_time(HOUR)

    assert scans.run() == (False, 2)
    site.pass_time(HOUR)
    assert scans.run() == (False, 0)


def test_who_switches_the_option_on_later_gets_the_attempts_beside_a_closed_quiz(site, scans):
    site.add(OTHER, timeclose=1_700_000_000)
    scans.run(download_open_quiz_attempts=False)

    assert scans.run() == (True, 0)


@pytest.mark.parametrize(
    'options',
    [
        {'download_open_quiz_attempts': False},
        {'download_quizzes': False},
        {'options_of_courses': {'101': {'download_open_quiz_attempts': False}}},
    ],
    ids=['off', 'without quizzes', 'off for the course'],
)
def test_with_the_option_off_no_rules_are_asked_and_nothing_costs_one_more_entry(site, scans, options):
    site.add(EXAM, EXAM_BROWSER)
    site.add(OTHER, timeopen=site.now + 2 * HOUR)

    assert scans.run(**options) == (False, 1)
    first = [call['wsfunction'] for call in site.fake.calls]
    assert first.count(LIST) == 1
    assert RULES not in first
    for _ in range(3):
        site.pass_time(HOUR)
        assert scans.run(**options) == (False, 0)
        assert site.fake.calls_of(LIST) == site.fake.calls_of(RULES) == []
        assert len(site.fake.calls_of(UPDATES)) >= 1
        assert changed_files(scans.changes) == []
    site.change(OTHER)
    assert scans.run(**options) == (False, 1)
    site.pass_time(HOUR)
    assert scans.run(full_sync=True, **options) == (False, 1)


def test_what_the_option_noted_costs_no_entry_after_it_is_switched_off(site, scans):
    site.add(EXAM, EXAM_BROWSER)
    scans.run()
    site.pass_time(HOUR)

    assert scans.run(download_open_quiz_attempts=False) == (False, 0)
    assert scans.run() == (False, 0)
