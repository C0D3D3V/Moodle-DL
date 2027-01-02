"""
What the user excluded is not asked for, because some of these requests log a view that teachers see. The saved files of
an excluded section stay, wherever a teacher moves their activities.
"""

import json
import sqlite3
from dataclasses import replace

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.file_naming import FileNaming
from moodle_dl.moodle.wanted_activities import WantedActivities
from moodle_dl.types import Course, File
from tests.conftest import changed_files, load_configured, sync
from tests.core.test_missing_files import ALL_OPTIONS, add_every_activity
from tests.core.test_quiz_rules import DATE, EXAM, EXAM_BROWSER, HOUR, OPEN, OTHER, SECOND_EXAM, Scans, SiteWithRules
from tests.fake_forum import Forum
from tests.fake_moodle import file_error, section
from tests.run_time import check_that_work_grows_with_length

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
LIST = 'mod_quiz_get_quizzes_by_courses'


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


def test_a_course_without_a_wanted_quiz_is_not_asked_for_its_quizzes(archive):
    "An empty list of courses would bring those of all courses."
    archive.sync()
    rows = archive.rows()

    assert archive.sync(EXCLUDED, OFF_COURSE_PAGE) == []
    assert archive.site.calls_of(LIST) == []
    assert archive.sync() == []
    assert archive.rows() == rows


def test_the_list_of_quizzes_names_only_courses_with_a_wanted_quiz(archive):
    archive.site.add_course(202, 'Physics', [section(21, 'Week 1', [])])

    archive.sync(EXCLUDED, OFF_COURSE_PAGE)

    [call] = archive.site.calls_of(LIST)
    assert [value for key, value in call.items() if key.startswith('courseids')] == ['202']


def take_off_page(site, module_id):
    "@return: Brings the activity back into the section"
    [module] = [
        module for entry in site.course_contents[101] for module in entry['modules'] if module['id'] == module_id
    ]
    move(site, module_id, None)
    return lambda: site.course_contents[101][1]['modules'].append(module)


@pytest.mark.parametrize('excluded_ids', [[OFF_COURSE_PAGE], [-1], [EXCLUDED, OFF_COURSE_PAGE]])
@pytest.mark.parametrize('module_id', DETAILS)
def test_an_activity_that_leaves_the_course_page_and_comes_back_changes_nothing(archive, module_id, excluded_ids):
    move(archive.site, module_id, INCLUDED)
    archive.sync()
    rows, files = archive.rows(), archive.files()

    bring_back = take_off_page(archive.site, module_id)
    assert archive.sync(*excluded_ids) == []
    assert DETAILS[module_id].isdisjoint(archive.asked())
    bring_back()
    assert archive.sync(*excluded_ids) == []

    assert archive.site.downloads == []
    assert (archive.rows(), archive.files()) == (rows, files)


def test_an_activity_that_is_gone_counts_as_deleted_also_without_those_off_the_course_page(archive):
    archive.sync()
    move(archive.site, ASSIGNMENT, None)
    archive.site.ws['mod_assign_get_assignments'] = {'courses': []}

    assert (ASSIGNMENT, 'grade', True) in archive.sync(OFF_COURSE_PAGE)


def test_an_entry_of_an_older_version_moves_if_its_activity_is_shown_in_an_included_section(archive):
    bring_back = take_off_page(archive.site, WORKSHOP)
    archive.sync()
    with sqlite3.connect(archive.database.db_file) as connection:
        connection.execute('UPDATE files SET section_id = -1, module_id = 1 WHERE module_id = ?', (WORKSHOP,))
    bring_back()
    for entry in archive.site.course_contents[101]:
        for module in entry['modules']:
            module['instance'] = 1 if module['id'] == WORKSHOP else 9000 + module['id']

    archive.sync(-1)

    assert archive.site.downloads == []


def test_many_excluded_activities_do_not_slow_down_the_check():
    "Each file looks up its activity. It does not go through all of them."

    def check(length):
        count = length // 20
        modules = [{'id': id_, 'name': '', 'modname': 'forum', 'instance': id_} for id_ in range(count)]
        wanted = WantedActivities(ConfigThatExcludes(EXCLUDED), {101: [section(EXCLUDED, 'Week 1', modules)]})
        course = Course(101, 'Analysis', naming=FileNaming(restricted=False))
        course.unread_parts.append(wanted.find_part_left_out(101, {}))
        files = [forum_file(module_id) for module_id in range(count)]
        assert sum(map(course.is_unread, files)) == count

    check_that_work_grows_with_length(check)


class ConfigThatExcludes:
    def __init__(self, *section_ids):
        self.section_ids = list(section_ids)

    def get_excluded_sections(self, _course_id):
        return self.section_ids


def forum_file(module_id):
    return File(
        module_id=module_id,
        section_name='Week 2',
        section_id=INCLUDED,
        module_name='Questions',
        content_filepath='/',
        content_filename='a.pdf',
        content_fileurl='',
        content_filesize=1,
        content_timemodified=1,
        module_modname='forum',
        content_type='forum_file',
        content_isexternalfile=False,
    )


@pytest.mark.parametrize(('first', 'then', 'arrives'), [(INCLUDED, EXCLUDED, False), (EXCLUDED, INCLUDED, True)])
def test_a_file_that_failed_follows_its_forum_into_another_section(workdir, fake_moodle, first, then, arrives):
    Forum(fake_moodle, 1)
    fake_moodle.course_contents[101].append(section(INCLUDED, 'Week 2', []))
    move(fake_moodle, 601, first)
    address = Forum.attachment(1)
    fake_moodle.file_errors[address] = file_error('filenotfound', status=404)
    sync(*load_configured(workdir, fake_moodle, download_forums=True))
    fake_moodle.file_errors.clear()
    move(fake_moodle, 601, then)

    excludes = {'options_of_courses': {'101': {'excluded_sections': [EXCLUDED]}}}
    changes, failed = sync(*load_configured(workdir, fake_moodle, download_forums=True, **excludes))

    assert failed == []
    assert [file.content_filename for file in changed_files(changes)] == (['1.pdf'] if arrives else [])


def test_a_file_that_failed_waits_while_a_teacher_hides_its_excluded_section(workdir, fake_moodle):
    Forum(fake_moodle, 1)
    address = Forum.attachment(1)
    fake_moodle.file_errors[address] = file_error('filenotfound', status=404)
    sync(*load_configured(workdir, fake_moodle, download_forums=True))
    shown = fake_moodle.course_contents[101], fake_moodle.ws['mod_forum_get_forums_by_courses']
    fake_moodle.course_contents[101], fake_moodle.ws['mod_forum_get_forums_by_courses'] = [], []
    fake_moodle.downloads.clear()

    excludes = {'options_of_courses': {'101': {'excluded_sections': [EXCLUDED]}}}
    sync(*load_configured(workdir, fake_moodle, download_forums=True, **excludes))
    downloads_while_hidden = list(fake_moodle.downloads)
    fake_moodle.file_errors.clear()
    fake_moodle.course_contents[101], fake_moodle.ws['mod_forum_get_forums_by_courses'] = shown
    includes = {'options_of_courses': {'101': {'excluded_sections': []}}}
    changes, failed = sync(*load_configured(workdir, fake_moodle, download_forums=True, **includes))

    assert downloads_while_hidden == []
    assert failed == []
    assert [file.content_filename for file in changed_files(changes)] == ['1.pdf']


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


def test_the_rules_of_a_wanted_exam_spare_those_of_an_excluded_one(scans):
    scans.site.add(EXAM, EXAM_BROWSER)
    scans.site.add(SECOND_EXAM, EXAM_BROWSER)
    move(scans.site.fake, SECOND_EXAM, INCLUDED)

    scans.run(**EXCLUDES_WEEK_1)

    assert scans.asked_quizzes() == [SECOND_EXAM]
