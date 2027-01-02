"""
What the user excluded is not asked for, because some of these requests log a view that teachers see. The saved files of
an excluded section stay, wherever a teacher moves their activities.
"""

import json
import sqlite3
from dataclasses import replace

import pytest

from moodle_dl.database import StateRecorder
from tests.conftest import changed_files, load_configured, sync
from tests.core.test_missing_files import ALL_OPTIONS, add_every_activity
from tests.core.test_quiz_rules import DATE, EXAM, EXAM_BROWSER, HOUR, OPEN, OTHER, Scans, SiteWithRules
from tests.fake_moodle import section

EXCLUDED, INCLUDED, OFF_COURSE_PAGE = 11, 12, -3
ASSIGNMENT, LESSON, QUIZ, WORKSHOP, DATABASE = 502, 503, 701, 702, 703
CHECK = 'core_course_check_updates'
STATUS = 'mod_assign_get_submission_status'
PAGE = 'mod_lesson_get_page_data'
DETAILS = {
    ASSIGNMENT: {STATUS, 'mod_assign_get_submissions'},
    LESSON: {
        'mod_lesson_get_user_attempt',
        'mod_lesson_get_lesson_access_information',
        'mod_lesson_get_questions_attempts',
        'mod_lesson_get_content_pages_viewed',
        PAGE,
    },
    QUIZ: {'mod_quiz_get_user_attempts', 'mod_quiz_get_attempt_review'},
    WORKSHOP: {
        'mod_workshop_get_submissions',
        'mod_workshop_get_reviewer_assessments',
        'mod_workshop_get_submission',
        'mod_workshop_get_grades',
    },
    DATABASE: {'mod_data_get_data_access_information', 'mod_data_get_entries'},
}
ALL_DETAILS = set().union(*DETAILS.values())
LISTS = {
    'mod_assign_get_assignments',
    'mod_lesson_get_lessons_by_courses',
    'mod_quiz_get_quizzes_by_courses',
    'mod_workshop_get_workshops_by_courses',
    'mod_data_get_databases_by_courses',
}


@pytest.fixture
def site(fake_moodle):
    add_every_activity(fake_moodle)
    # An event belongs to no section.
    fake_moodle.ws['core_calendar_get_calendar_events'] = {'events': []}
    fake_moodle.course_contents[101].append(section(INCLUDED, 'Week 2', []))
    return fake_moodle


class Archive:
    def __init__(self, folder, site):
        self.folder = folder
        self.site = site

    def sync(self, *excluded_ids, full_sync=False) -> list[tuple]:
        "@return: What the user hears of"
        self.site.calls.clear()
        self.site.downloads.clear()
        options = {'options_of_courses': {'101': {'excluded_sections': list(excluded_ids)}}}
        config, opts = load_configured(self.folder, self.site, **ALL_OPTIONS, **options)
        self.database = StateRecorder(config, opts)
        changes, failed = sync(config, replace(opts, full_sync=full_sync))
        assert failed == []
        return sorted((file.module_id, file.content_filename, file.deleted) for file in changed_files(changes))

    def asked(self) -> set[str]:
        return {call['wsfunction'] for call in self.site.calls}

    def rows(self) -> list[tuple]:
        with sqlite3.connect(self.database.db_file) as connection:
            return connection.execute(
                'SELECT module_id, content_filepath, content_filename, deleted, modified FROM files ORDER BY file_id'
            ).fetchall()

    def files(self) -> dict[str, bytes]:
        return {
            str(path.relative_to(self.folder)): path.read_bytes()
            for path in self.folder.rglob('*')
            if path.is_file() and path.parent != self.folder
        }


@pytest.fixture
def archive(workdir, site):
    return Archive(workdir, site)


def move(site, module_id, section_id):
    sections = site.course_contents[101]
    [module] = [module for entry in sections for module in entry['modules'] if module['id'] == module_id]
    for entry in sections:
        entry['modules'] = [other for other in entry['modules'] if other['id'] != module_id]
        if entry['id'] == section_id:
            entry['modules'].append(module)


@pytest.mark.parametrize('full_sync', [False, True])
def test_no_details_of_an_excluded_section_are_asked_for(archive, full_sync):
    archive.sync(full_sync=full_sync)
    assert ALL_DETAILS <= archive.asked()

    assert archive.sync(EXCLUDED, full_sync=full_sync) == []

    assert ALL_DETAILS.isdisjoint(archive.asked())
    assert archive.site.calls_of(CHECK) == []


@pytest.mark.parametrize('module_id', DETAILS)
def test_in_a_new_archive_only_the_activity_in_the_included_section_is_asked_for(archive, module_id):
    move(archive.site, module_id, INCLUDED)

    news = archive.sync(EXCLUDED)

    assert archive.asked() & ALL_DETAILS == DETAILS[module_id]
    assert {module for module, _, _ in news} == {module_id}


def test_an_excluded_section_that_is_included_again_brings_everything_once(archive, caplog):
    archive.sync()
    rows, files = archive.rows(), archive.files()
    caplog.clear()

    assert archive.sync(EXCLUDED) == []
    assert 'Not everything of these activities was read' not in caplog.text
    assert archive.sync() == []
    assert archive.site.downloads == []
    assert {STATUS, PAGE}.isdisjoint(archive.asked())
    assert (archive.rows(), archive.files()) == (rows, files)


def test_what_changed_in_an_excluded_section_arrives_when_it_is_included(archive):
    archive.sync()
    archive.site.ws[STATUS] = {'feedback': {'gradefordisplay': '90 / 100', 'gradeddate': 2}}
    archive.site.report_change(ASSIGNMENT, 'grades')
    assert archive.sync(EXCLUDED) == []

    assert archive.sync() == [(ASSIGNMENT, 'grade', False)]
    assert len(archive.site.calls_of(STATUS)) == 1


@pytest.mark.parametrize('full_sync', [False, True])
@pytest.mark.parametrize('module_id', [*DETAILS, 601, 700])
def test_an_activity_that_moves_into_an_excluded_section_and_back_changes_nothing(archive, module_id, full_sync):
    move(archive.site, module_id, INCLUDED)
    archive.sync()
    rows, files = archive.rows(), archive.files()

    move(archive.site, module_id, EXCLUDED)
    assert archive.sync(EXCLUDED, full_sync=full_sync) == []
    assert DETAILS.get(module_id, set()).isdisjoint(archive.asked())
    move(archive.site, module_id, INCLUDED)
    assert archive.sync(EXCLUDED, full_sync=full_sync) == []

    assert archive.site.downloads == []
    assert (archive.rows(), archive.files()) == (rows, files)


@pytest.mark.parametrize('module_id', DETAILS)
def test_an_activity_that_leaves_an_excluded_section_arrives_once(archive, module_id):
    archive.sync(EXCLUDED)

    move(archive.site, module_id, INCLUDED)

    assert {module for module, _, _ in archive.sync(EXCLUDED)} == {module_id}
    assert archive.sync(EXCLUDED) == []


def test_an_activity_that_is_gone_from_an_included_section_still_counts_as_deleted(archive):
    move(archive.site, ASSIGNMENT, INCLUDED)
    archive.sync()
    move(archive.site, ASSIGNMENT, None)
    archive.site.ws['mod_assign_get_assignments'] = {'courses': []}

    news = archive.sync(EXCLUDED)

    assert (ASSIGNMENT, 'grade', True) in news
    assert {module for module, _, _ in news} == {ASSIGNMENT}


def test_an_activity_that_moodle_shows_in_two_sections_is_read_if_one_is_included(archive):
    first, second = archive.site.course_contents[101]
    second['modules'] += [module for module in first['modules'] if module['id'] == ASSIGNMENT]

    archive.sync(EXCLUDED)

    assert archive.asked() & ALL_DETAILS == DETAILS[ASSIGNMENT]


@pytest.mark.parametrize(
    ('excluded_id', 'is_asked'), [(EXCLUDED, True), (INCLUDED, False)], ids=['parent', 'subsection']
)
def test_an_excluded_section_does_not_exclude_its_subsections(archive, excluded_id, is_asked):
    move(archive.site, ASSIGNMENT, INCLUDED)
    parent, subsection = archive.site.course_contents[101]
    parent.update(component=None, itemid=None)
    parent['modules'].append(
        {
            'id': 900,
            'name': 'Week 2',
            'modname': 'subsection',
            'instance': 5,
            'customdata': json.dumps({'sectionid': str(INCLUDED)}),
        }
    )
    subsection.update(component='mod_subsection', itemid=5)

    archive.sync(excluded_id)

    assert bool(archive.site.calls_of(STATUS)) is is_asked


def test_a_course_without_a_wanted_activity_is_not_asked_for_its_lists(archive):
    "An empty list of courses would bring those of all courses."
    archive.sync()
    rows = archive.rows()

    assert archive.sync(EXCLUDED, OFF_COURSE_PAGE) == []
    assert LISTS.isdisjoint(archive.asked())
    assert archive.sync() == []
    assert archive.rows() == rows


def test_the_lists_name_only_courses_with_a_wanted_activity(archive):
    archive.site.add_course(202, 'Physics', [section(21, 'Week 1', [])])

    archive.sync(EXCLUDED, OFF_COURSE_PAGE)

    for function in LISTS:
        [call] = archive.site.calls_of(function)
        assert [value for key, value in call.items() if key.startswith('courseids')] == ['202']


@pytest.mark.parametrize('excluded_ids', [[], [OFF_COURSE_PAGE], [-1]])
def test_an_activity_off_the_course_page_is_left_out_only_with_its_own_section(archive, excluded_ids):
    move(archive.site, ASSIGNMENT, None)
    archive.sync()
    rows = archive.rows()

    assert archive.sync(EXCLUDED, *excluded_ids) == []

    assert bool(archive.site.calls_of('mod_assign_get_submissions')) is (excluded_ids == [])
    assert archive.rows() == rows


class SiteWithTwoSections(SiteWithRules):
    def __init__(self, fake_moodle):
        super().__init__(fake_moodle)
        fake_moodle.course_contents[101].append(section(INCLUDED, 'Week 2', []))


@pytest.fixture
def scans(workdir, fake_moodle, monkeypatch):
    site = SiteWithTwoSections(fake_moodle)
    monkeypatch.setattr('moodle_dl.moodle.request_helper.RequestHelper._parse_server_time', lambda *_args: site.now)
    return Scans(workdir, site)


EXCLUDES_WEEK_1 = {'options_of_courses': {'101': {'excluded_sections': [EXCLUDED]}}}


@pytest.mark.parametrize('reads_open_attempts', [False, True])
def test_a_change_of_an_excluded_exam_logs_no_refused_access(scans, reads_open_attempts):
    options = {'download_open_quiz_attempts': reads_open_attempts, **EXCLUDES_WEEK_1}
    scans.site.add(EXAM, EXAM_BROWSER)
    scans.run(**options)
    scans.site.pass_time(HOUR)
    scans.site.change(EXAM, timeclose=1_900_000_000)

    assert scans.run(**options) == (False, 0)


def test_the_rules_of_an_excluded_exam_are_not_asked_if_no_quiz_is_wanted(scans):
    scans.site.add(EXAM, EXAM_BROWSER)

    # The list can have a quiz that the course page does not show. It costs one entry.
    assert scans.run(**EXCLUDES_WEEK_1) == (False, 1)
    assert scans.asked_quizzes() == []


def test_a_closed_quiz_in_an_excluded_section_does_not_hold_back_the_open_attempt_of_another(scans):
    scans.site.add(OTHER, DATE, timeclose=1_700_000_000)
    move(scans.site.fake, OPEN, INCLUDED)

    assert scans.run(**EXCLUDES_WEEK_1) == (True, 0)
    assert scans.site.fake.calls_of('mod_quiz_get_user_attempts')[0]['quizid'] == str(OPEN)
