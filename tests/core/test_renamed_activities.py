"""An activity with a new name takes its files along: once, without a download, and without touching anything else."""

import json
import re
from dataclasses import replace
from pathlib import Path
from urllib.parse import unquote

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.task import Task
from moodle_dl.moodle.mods import quiz
from moodle_dl.moodle.mods.lesson import LessonMod
from moodle_dl.notifications.news import State, collect_news
from tests.conftest import changed_files, load_configured, sync
from tests.core import test_lesson_feedback, test_quiz_review
from tests.core.test_ims_packages import PAGES, links_in, package, pages_behind_links, set_intro
from tests.core.test_moved_files import (
    MODIFIED,
    assert_next_syncs_do_nothing,
    files_on_disk,
    pending_notifications,
    resource,
    url_activity,
)
from tests.core.test_remembered_answers import set_lesson
from tests.fake_forum import PDF, Forum
from tests.fake_moodle import moodle_error, section
from tests.fake_quiz import REVIEW, add_quiz, answered_question, attempt
from tests.saved_pages import assert_shows_everything_offline, load_recorded

OPTIONS = {
    f'download_{kind}': True
    for kind in (
        'submissions',
        'descriptions',
        'links_in_descriptions',
        'databases',
        'forums',
        'quizzes',
        'lessons',
        'workshops',
        'books',
    )
} | {'write_link': True}


PACKAGE_ENTRY = {
    'title': 'Start',
    'href': 'shared/launchpage.html',
    'level': 0,
    'subitems': [{'title': 'Part 1', 'href': 'lessons/part%201.html', 'level': 1, 'subitems': []}],
}
SHEET_KEY = '101::501::assign_file::/::sheet.pdf'


def moodle_file(site, path, content=b'content', filepath='/', timemodified=MODIFIED):
    return {
        'filename': path.rpartition('/')[2],
        'filepath': filepath,
        'filesize': len(content),
        'fileurl': site.add_file(path, content),
        'timemodified': timemodified,
    }


class Course:
    "The course 101 with the activities that a test adds. Each has its own name, which the test can change."

    def __init__(self, site):
        self.site = site
        self.section_of = {}
        self.names = {}
        self.activities = {}
        self.assignments = {}

    def add(self, module_id, build, name='Essay', week='Week 1'):
        "@param build: Gets the module id and the name, sets the answers of Moodle and returns the activity"
        self.activities[module_id] = build
        self.names[module_id] = name
        self.section_of[module_id] = week
        self.publish()

    def rename(self, module_id, name, week=None):
        self.names[module_id] = name
        self.section_of[module_id] = week or self.section_of[module_id]
        self.publish()

    def publish(self):
        sections = {}
        for module_id, build in self.activities.items():
            sections.setdefault(self.section_of[module_id], []).append(build(module_id, self.names[module_id]))
        self.site.ws['core_enrol_get_users_courses'] = []
        self.site.add_course(
            101,
            'Linear Algebra',
            [section(11 + int(name[-1]), name, modules) for name, modules in sorted(sections.items())],
        )

    def assign(self, module_id, name):
        "With an intro that shows a picture and links a page, an attachment, a submission and a grade"
        picture = self.site.add_file(f'{module_id}/mod_assign/intro/0/plot.png', b'plot')
        intro = f'<p>Prove it.</p><img src="{picture}"><a href="https://example.org/{module_id}">x</a>'
        self.assignments[module_id] = {
            'id': module_id,
            'cmid': module_id,
            'course': 101,
            'name': name,
            'timemodified': MODIFIED,
            'intro': intro,
            'introfiles': [],
            'introattachments': [moodle_file(self.site, f'{module_id}/mod_assign/introattachment/sheet.pdf')],
        }
        self.site.ws['mod_assign_get_assignments'] = {
            'courses': [{'id': 101, 'assignments': list(self.assignments.values())}]
        }
        self.site.ws['mod_assign_get_submissions'] = {'assignments': []}
        self.site.ws['mod_assign_get_submission_status'] = lambda form: {
            'lastattempt': {
                'submission': {
                    'plugins': [
                        {
                            'type': 'file',
                            'fileareas': [
                                {
                                    'area': 'submission_files',
                                    'files': [
                                        moodle_file(
                                            self.site, f'{form["assignid"]}/assignsubmission_file/files/mine.pdf'
                                        )
                                    ],
                                }
                            ],
                        }
                    ]
                }
            },
            'feedback': {'gradefordisplay': '9 / 10', 'gradeddate': MODIFIED},
        }
        return {'id': module_id, 'name': name, 'modname': 'assign'}

    def folder(self, module_id, name):
        self.site.ws['mod_folder_get_folders_by_courses'] = {
            'folders': [
                {
                    'id': 1,
                    'coursemodule': module_id,
                    'course': 101,
                    'name': name,
                    'intro': '<p>Read it</p>',
                    # Moodle sets the time of the folder when its name changes.
                    'timemodified': MODIFIED + len(name),
                }
            ]
        }
        contents = [
            {'type': 'file', **moodle_file(self.site, f'{module_id}/mod_folder/content/1/{path}', filepath=filepath)}
            for path, filepath in (('a.pdf', '/'), ('week1/b.pdf', '/week1/'))
        ]
        return {'id': module_id, 'name': name, 'modname': 'folder', 'contents': contents}

    page_time = MODIFIED

    def page(self, module_id, name):
        picture = self.site.add_file(f'{module_id}/mod_page/content/0/plot.png', b'plot')
        self.site.ws['mod_page_get_pages_by_courses'] = {
            'pages': [
                {
                    'id': 1,
                    'coursemodule': module_id,
                    'course': 101,
                    'name': name,
                    'intro': '<p>About</p>',
                    'content': f'<p>Text</p><img src="{picture}">',
                    'timemodified': self.page_time,
                }
            ]
        }
        return {'id': module_id, 'name': name, 'modname': 'page'}

    revision = 1

    def book(self, module_id, name):
        self.site.ws['mod_book_get_books_by_courses'] = {
            'books': [
                {
                    'id': 1,
                    'coursemodule': module_id,
                    'course': 101,
                    'name': name,
                    'intro': '<p>A book</p>',
                    'timemodified': MODIFIED,
                }
            ]
        }
        content = f'<p>Chapter, edition {self.revision}</p>'.encode()
        chapter = moodle_file(
            self.site, f'{module_id}/mod_book/chapter/{self.revision}/index.html', content, '/7/', self.revision
        )
        structure = [{'title': 'One', 'href': '7/index.html', 'level': 0, 'hidden': '0', 'subitems': []}]
        contents = [
            {'type': 'content', 'filename': 'structure', 'filepath': '/', 'content': json.dumps(structure)},
            {'type': 'file', 'content': 'One', **chapter},
        ]
        return {'id': module_id, 'name': name, 'modname': 'book', 'contents': contents}

    package_pages = PAGES

    def package(self, module_id, name):
        set_intro(self.site, '<p>Read it</p>', module_id=module_id)
        modified = MODIFIED + self.revision
        return package(self.site, self.package_pages, [PACKAGE_ENTRY], self.revision, modified, module_id, name)

    def database(self, module_id, name):
        self.site.ws['mod_data_get_databases_by_courses'] = {
            'databases': [{'id': 1, 'coursemodule': module_id, 'course': 101, 'name': name, 'intro': '<p>Data</p>'}]
        }
        self.site.ws['mod_data_get_data_access_information'] = {'timeavailable': True}
        self.site.ws['mod_data_get_entries'] = {
            'entries': [{'contents': [{'files': [moodle_file(self.site, f'{module_id}/mod_data/content/1/row.pdf')]}]}],
            'totalcount': 1,
        }
        return {'id': module_id, 'name': name, 'modname': 'data'}

    def workshop(self, module_id, name):
        self.site.ws['mod_workshop_get_workshops_by_courses'] = {
            'workshops': [
                {
                    'id': 1,
                    'coursemodule': module_id,
                    'course': 101,
                    'name': name,
                    'intro': '<p>Shop</p>',
                    'conclusion': '<p>Done</p>',
                    'instructauthorsfiles': [moodle_file(self.site, f'{module_id}/mod_workshop/instructauthors/h.pdf')],
                }
            ]
        }
        return {'id': module_id, 'name': name, 'modname': 'workshop'}

    def quiz(self, module_id, name):
        del module_id
        add_quiz(self.site, attempt(7, 'finished'), name=name, intro='<p>Quiz</p>')
        self.site.ws['mod_quiz_get_attempt_review'] = {'questions': [answered_question(self.site, 7, 'proof.pdf')]}
        return {'id': 602, 'name': name, 'modname': 'quiz'}

    def lesson(self, module_id, name):
        self.site.ws['mod_lesson_get_lessons_by_courses'] = {
            'lessons': [{'id': 4, 'course': 101, 'coursemodule': module_id, 'name': name, 'intro': '<p>Lesson</p>'}]
        }
        set_lesson(self.site, {1: '<p>Vectors</p>'})
        return {'id': module_id, 'name': name, 'modname': 'lesson'}

    def choice(self, module_id, name):
        return {'id': module_id, 'name': name, 'modname': 'choice', 'description': '<p>Which one?</p>'}

    def resource(self, module_id, name):
        return {**resource(self.site, module_id), 'name': name, 'description': '<p>The slides</p>'}

    def url(self, module_id, name):
        activity = url_activity(module_id, name, 'https://example.org/page')
        return {**activity, 'description': '<p>A link</p>'}


@pytest.fixture
def course(fake_moodle):
    return Course(fake_moodle)


@pytest.fixture
def configured(workdir, fake_moodle):
    return load_configured(workdir, fake_moodle, **OPTIONS)


def load_flat(workdir, site):
    options = {'101': {'original_course_name': 'Linear Algebra', 'create_directory_structure': False}}
    return load_configured(workdir, site, **OPTIONS, options_of_courses=options)


def states_of(files):
    return {
        'modified' if file.modified else 'moved' if file.moved else 'deleted' if file.deleted else 'new'
        for file in files
    }


def assert_rename_moves_all(configured, site, workdir, rename, old='Essay', new='Renamed'):
    "Every file has the same content at the new path, and nothing else happens."
    before = files_on_disk(workdir)
    assert any(old in path for path in before)
    pending_notifications(*configured)
    downloads = len(site.downloads)

    rename()
    _, failed = sync(*configured)

    assert failed == []
    assert files_on_disk(workdir) == {path.replace(old, new): content for path, content in before.items()}
    assert len(site.downloads) == downloads
    moved = pending_notifications(*configured)
    assert states_of(moved) == {'moved'}
    assert len(moved) == sum(old in path for path in before)
    assert_next_syncs_do_nothing(*configured, site)
    assert_entries_fit_the_disk(configured, workdir)


def assert_entries_fit_the_disk(configured, workdir):
    entries = changed_files(StateRecorder(*configured).get_stored_files())
    paths = [Path(entry.saved_to) for entry in entries]
    assert len(paths) == len(set(paths))
    assert all(path.is_relative_to(workdir) and path.is_file() for path in paths)


@pytest.mark.parametrize(
    ('kind', 'module_id', 'count'),
    [
        ('assign', 501, 6),
        ('folder', 502, 3),
        ('page', 503, 3),
        ('book', 504, 3),
        ('package', 501, 5),
        ('database', 505, 2),
        ('workshop', 506, 3),
        ('quiz', 602, 3),
        ('lesson', 507, 3),
        ('choice', 508, 1),
    ],
)
def test_renamed_activity_takes_all_its_files_along(configured, fake_moodle, course, workdir, kind, module_id, count):
    course.add(module_id, getattr(course, kind))
    sync(*configured)
    assert len(files_on_disk(workdir)) == count

    assert_rename_moves_all(configured, fake_moodle, workdir, lambda: course.rename(module_id, 'Renamed'))


@pytest.mark.parametrize('kind', ['resource', 'url'])
def test_only_what_is_named_after_the_activity_moves_without_a_folder(configured, course, workdir, kind, fake_moodle):
    course.add(501, getattr(course, kind))
    sync(*configured)
    names = {path.replace('Essay', 'Renamed') for path in files_on_disk(workdir)}
    pending_notifications(*configured)

    course.rename(501, 'Renamed')
    sync(*configured)

    assert set(files_on_disk(workdir)) == names
    assert states_of(pending_notifications(*configured)) == {'moved'}
    assert_next_syncs_do_nothing(*configured, fake_moodle)
    assert_entries_fit_the_disk(configured, workdir)


def test_shortcut_that_the_student_deleted_stays_away(configured, fake_moodle, course, workdir):
    course.add(501, course.url)
    sync(*configured)
    pending_notifications(*configured)
    for path in workdir.rglob('Essay.*'):
        if path.suffix != '.md':
            path.unlink()

    course.rename(501, 'Renamed')
    sync(*configured)

    assert list(files_on_disk(workdir)) == ['Week 1/Renamed.md']
    assert len(pending_notifications(*configured)) == 1
    assert_next_syncs_do_nothing(*configured, fake_moodle)


@pytest.mark.parametrize('name', ['  Essay ', 'Ess\xaday', 'Essay.'])
def test_name_that_gives_the_same_folder_changes_nothing(configured, fake_moodle, course, name):
    course.add(501, course.assign)
    sync(*configured)
    course.rename(501, name)

    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_empty_name_moves_nothing(configured, fake_moodle, course, workdir):
    course.add(501, course.assign)
    sync(*configured)
    before = files_on_disk(workdir)
    course.rename(501, '')

    assert_next_syncs_do_nothing(*configured, fake_moodle)
    assert files_on_disk(workdir) == before


def test_first_name_of_a_quiz_does_not_split_its_files(configured, fake_moodle, course, workdir):
    course.add(602, course.quiz, name='')
    sync(*configured)
    before = files_on_disk(workdir)

    course.rename(602, 'Renamed')
    _, failed = sync(*configured)

    assert failed == []
    assert files_on_disk(workdir) == before
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_flat_course_moves_only_what_is_named_after_the_activity(workdir, fake_moodle, course):
    configured = load_flat(workdir, fake_moodle)
    course.add(501, course.assign)
    course.add(503, course.page)
    sync(*configured)
    before = files_on_disk(workdir)
    pending_notifications(*configured)

    course.rename(501, 'Renamed')
    course.rename(503, 'Notes', week='Week 2')
    sync(*configured)

    assert set(files_on_disk(workdir)) == {path.replace('Essay', 'Notes') for path in before}
    assert states_of(pending_notifications(*configured)) == {'moved'}
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_new_name_and_new_section_at_once(configured, fake_moodle, course, workdir):
    course.add(501, course.assign)
    sync(*configured)
    downloads = len(fake_moodle.downloads)

    course.rename(501, 'Renamed', week='Week 2')
    sync(*configured)

    names = sorted(path for path in files_on_disk(workdir) if 'example.org' not in path)
    assert names == [
        'Week 1/Essay/Assignment intro.md',
        'Week 1/Essay/submissions/grade.md',
        'Week 2/Renamed/Assignment intro.md',
        'Week 2/Renamed/plot.png',
        'Week 2/Renamed/sheet.pdf',
        'Week 2/Renamed/submissions/grade.md',
        'Week 2/Renamed/submissions/mine.pdf',
    ]
    assert len(fake_moodle.downloads) == downloads
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_changed_file_takes_its_old_version_to_the_new_folder(configured, fake_moodle, course, workdir):
    course.add(503, course.page)
    sync(*configured)
    pending_notifications(*configured)

    course.page_time = MODIFIED + 100
    course.rename(503, 'Renamed')
    sync(*configured)

    assert sorted(files_on_disk(workdir)) == [
        'Week 1/Renamed/Page intro.md',
        'Week 1/Renamed/Renamed.html',
        'Week 1/Renamed/Renamed_old.html',
        'Week 1/Renamed/plot.png',
    ]
    page = files_on_disk(workdir)['Week 1/Renamed/Renamed.html']
    assert b'src="plot.png"' in page
    assert states_of(pending_notifications(*configured)) == {'modified', 'moved'}
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_book_that_is_renamed_and_changed_at_once_is_complete_in_the_new_folder(
    configured, fake_moodle, course, workdir
):
    course.add(504, course.book)
    sync(*configured)
    table = files_on_disk(workdir)['Week 1/Essay/Table of Contents.html']

    course.revision = 2
    course.rename(504, 'Renamed')
    sync(*configured)

    on_disk = files_on_disk(workdir)
    assert sorted(on_disk) == [
        'Week 1/Renamed/7/index.html',
        'Week 1/Renamed/7/index_old.html',
        'Week 1/Renamed/Book intro.md',
        'Week 1/Renamed/Table of Contents.html',
    ]
    assert b'edition 2' in on_disk['Week 1/Renamed/7/index.html']
    assert on_disk['Week 1/Renamed/Table of Contents.html'] == table
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def assert_links_of_package_work(folder):
    start, part = (folder / path for path in ('shared/launchpage.html', 'lessons/part 1.html'))
    assert links_in(folder / 'Table of Contents.html') == ['shared/launchpage.html', 'lessons/part%201.html']
    assert pages_behind_links(folder / 'Table of Contents.html') == [start.read_bytes(), part.read_bytes()]
    assert pages_behind_links(start) == [part.read_bytes()]


def test_links_in_a_renamed_package_still_work(configured, fake_moodle, course, workdir):
    course.add(501, course.package)
    sync(*configured)

    assert_rename_moves_all(configured, fake_moodle, workdir, lambda: course.rename(501, 'Renamed'))

    assert_links_of_package_work(workdir / 'Linear Algebra/Week 1/Renamed')


def test_package_that_is_renamed_and_uploaded_again_is_complete_in_the_new_folder(
    configured, fake_moodle, course, workdir
):
    course.add(501, course.package)
    sync(*configured)
    before = files_on_disk(workdir)
    fake_moodle.downloads.clear()

    # Each upload gives all pages another address and time, so they count as changed, unlike the table and the intro.
    course.revision = 2
    course.package_pages = {**PAGES, 'lessons/part 1.html': b'<h1>Part 1, corrected</h1>'}
    course.rename(501, 'Renamed')
    _, failed = sync(*configured)

    assert failed == []
    on_disk = files_on_disk(workdir)
    assert all(path.startswith('Week 1/Renamed/') for path in on_disk)
    current = {path: content for path, content in on_disk.items() if '_old' not in path}
    corrected = {'Week 1/Renamed/lessons/part 1.html': b'<h1>Part 1, corrected</h1>'}
    moved = {path.replace('Essay', 'Renamed'): content for path, content in before.items()}
    assert current == {**moved, **corrected}
    assert on_disk['Week 1/Renamed/lessons/part 1_old.html'] == PAGES['lessons/part 1.html']
    assert len(fake_moodle.downloads) == len(PAGES) - 1
    assert_links_of_package_work(workdir / 'Linear Algebra/Week 1/Renamed')
    assert_next_syncs_do_nothing(*configured, fake_moodle)
    assert_entries_fit_the_disk(configured, workdir)


def test_two_activities_that_swap_names_keep_their_contents_apart(configured, fake_moodle, course, workdir):
    course.add(501, course.assign, 'One')
    course.add(511, course.assign, 'Two')
    sync(*configured)

    course.rename(501, 'Two')
    course.rename(511, 'One')
    sync(*configured)

    for module_id, name in ((501, 'Two'), (511, 'One')):
        entries = changed_files(StateRecorder(*configured).get_stored_files())
        paths = [Path(entry.saved_to) for entry in entries if entry.module_id == module_id]
        assert len(paths) == 6
        assert all(path.is_file() and name in path.relative_to(workdir).parts for path in paths)
    assert len(files_on_disk(workdir)) == 12
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_only_the_renamed_one_of_two_activities_with_the_same_name_moves(configured, fake_moodle, course, workdir):
    course.add(501, course.assign)
    course.add(511, course.assign)
    sync(*configured)

    course.rename(511, 'Renamed')
    sync(*configured)

    on_disk = files_on_disk(workdir)
    assert sum(path.startswith('Week 1/Renamed/') for path in on_disk) == 6
    assert sum(path.startswith('Week 1/Essay/') for path in on_disk) == 6
    assert not any('_0' in path for path in on_disk if path.startswith('Week 1/Renamed/'))
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_files_of_the_student_stay_and_changes_come_along(configured, fake_moodle, course, workdir):
    course.add(501, course.assign)
    sync(*configured)
    week = workdir / 'Linear Algebra' / 'Week 1'
    (week / 'Essay' / 'notes.txt').write_bytes(b'notes')
    (week / 'Essay' / 'sheet.pdf').write_bytes(b'x')
    (week / 'Renamed').mkdir()
    (week / 'Renamed' / 'sheet.pdf').write_bytes(b'of the student')

    course.rename(501, 'Renamed')
    sync(*configured)

    on_disk = files_on_disk(workdir)
    assert on_disk['Week 1/Essay/notes.txt'] == b'notes'
    assert on_disk['Week 1/Renamed/sheet.pdf'] == b'of the student'
    assert on_disk['Week 1/Renamed/sheet_01.pdf'] == b'x'
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_file_that_the_student_deleted_stays_away_without_a_message(configured, fake_moodle, course, workdir):
    course.add(501, course.assign)
    sync(*configured)
    pending_notifications(*configured)
    essay = workdir / 'Linear Algebra' / 'Week 1' / 'Essay'
    (essay / 'sheet.pdf').unlink()
    (essay / 'Assignment intro.md').unlink()
    downloads = len(fake_moodle.downloads)

    course.rename(501, 'Renamed')
    sync(*configured)

    assert not any(path.endswith(('sheet.pdf', 'intro.md')) for path in files_on_disk(workdir))
    assert len(fake_moodle.downloads) == downloads
    reported = [file.content_filename for file in pending_notifications(*configured)]
    assert len(reported) == 4
    assert not {'sheet.pdf', 'Assignment intro'} & set(reported)
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_path_of_a_deleted_file_does_not_hold_back_the_one_that_takes_it(configured, fake_moodle, course, workdir):
    course.add(501, course.assign, 'One')
    course.add(511, course.assign, 'Two')
    sync(*configured)
    (workdir / 'Linear Algebra' / 'Week 1' / 'One' / 'Assignment intro.md').unlink()
    for names in (('Two', 'One'), ('Three', 'Four')):
        course.rename(501, names[0])
        course.rename(511, names[1])
        sync(*configured)

    assert 'Week 1/Four/Assignment intro.md' in files_on_disk(workdir)
    assert not any(path.startswith(('Week 1/One', 'Week 1/Two')) for path in files_on_disk(workdir))
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_label_with_another_text_is_another_one(configured, fake_moodle, course, workdir):
    texts = {'First': '<p>First</p>'}

    def label(module_id, name):
        return {'id': module_id, 'name': name, 'modname': 'label', 'description': texts.get(name, '<p>First</p>')}

    course.add(501, label, 'First')
    sync(*configured)
    course.rename(501, 'Own name')
    sync(*configured)
    assert sorted(files_on_disk(workdir)) == ['Week 1/Own name.md']

    texts['Second'] = '<p>Second</p>'
    course.rename(501, 'Second')
    sync(*configured)

    assert sorted(files_on_disk(workdir)) == ['Week 1/Own name.md', 'Week 1/Second.md']
    assert_next_syncs_do_nothing(*configured, fake_moodle)


@pytest.mark.parametrize('is_deleted_one_listed', [False, True])
def test_submissions_come_along_if_their_option_is_off_now(
    workdir, fake_moodle, course, configured, is_deleted_one_listed
):
    course.add(501, course.assign)
    sync(*configured)
    configured = load_configured(workdir, fake_moodle, **{**OPTIONS, 'download_submissions': False})
    if is_deleted_one_listed:
        sync(*configured)

    assert_rename_moves_all(configured, fake_moodle, workdir, lambda: course.rename(501, 'Renamed'))


INTRO = {'intro': '<p>Ask here</p>', 'introfiles': []}


def rename_forum(site, name, week='Week 1'):
    site.ws['mod_forum_get_forums_by_courses'][0]['name'] = name
    site.course_contents[101] = [section(11, week, [{'id': 601, 'name': name, 'modname': 'forum'}])]


@pytest.fixture
def forum(fake_moodle):
    forum = Forum(fake_moodle, 3)
    fake_moodle.ws['mod_forum_get_forums_by_courses'][0].update(INTRO)
    return forum


@pytest.mark.parametrize('is_full_sync', [False, True])
def test_renamed_forum_takes_its_old_posts_along(configured, fake_moodle, forum, workdir, is_full_sync):
    sync(*configured)
    assert len(files_on_disk(workdir)) == 1 + 3 * len(forum.subjects)
    config, opts = configured

    assert_rename_moves_all(
        (config, replace(opts, full_sync=is_full_sync)),
        fake_moodle,
        workdir,
        lambda: rename_forum(fake_moodle, 'Answers'),
        'Questions',
        'Answers',
    )


def test_new_post_that_shows_an_old_picture_lies_beside_the_old_posts(configured, fake_moodle, forum, workdir):
    sync(*configured)
    before = files_on_disk(workdir)
    forum.add_discussion(4, MODIFIED + 1000)
    picture = forum.picture
    forum.picture = lambda number: picture(1 if number == 4 else number)
    rename_forum(fake_moodle, 'Answers')

    sync(*configured)

    added = {'[4] Unknown.md', '4.pdf'}
    on_disk = files_on_disk(workdir)
    assert all(path.startswith('Week 1/Answers/') for path in on_disk)
    assert {path for path in on_disk if Path(path).name not in added} == {
        path.replace('Questions', 'Answers') for path in before
    }
    assert added <= {Path(path).name for path in on_disk}
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_missing_text_of_an_old_post_gives_no_empty_file(configured, fake_moodle, forum, workdir):
    sync(*configured)
    [post] = (workdir / 'Linear Algebra').rglob('?2] Unknown.md')
    post.unlink()
    left = files_on_disk(workdir)

    rename_forum(fake_moodle, 'Answers')
    _, failed = sync(*configured)

    assert failed == []
    assert files_on_disk(workdir) == {path.replace('Questions', 'Answers'): text for path, text in left.items()}
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_post_that_did_not_arrive_before_the_rename_goes_to_the_new_folder(configured, fake_moodle, forum, workdir):
    content = fake_moodle.files.pop(f'/webservice/pluginfile.php/{forum.attachment(2)}')
    sync(*configured)
    fake_moodle.files[f'/webservice/pluginfile.php/{forum.attachment(2)}'] = content

    rename_forum(fake_moodle, 'Answers')
    sync(*configured)

    on_disk = files_on_disk(workdir)
    assert all(path.startswith('Week 1/Answers/') for path in on_disk)
    assert '2.pdf' in {Path(path).name for path in on_disk}
    assert_next_syncs_do_nothing(*configured, fake_moodle)


@pytest.mark.parametrize('is_known', [False, True])
@pytest.mark.parametrize('is_repaired_at_once', [False, True])
def test_skipped_discussion_arrives_once_in_the_new_folder(
    configured, fake_moodle, forum, workdir, is_known, is_repaired_at_once
):
    read = fake_moodle.ws['mod_forum_get_discussion_posts']
    if is_known:
        sync(*configured)
        forum.add_reply(2, 50, MODIFIED + 1000)
    fake_moodle.ws['mod_forum_get_discussion_posts'] = lambda form: (
        moodle_error('codingerror', 'Coding error detected') if form['discussionid'] == '2' else read(form)
    )
    sync(*configured)
    new_files = {'[50] Unknown response to [2].md'} if is_known else {'[2] Unknown.md', '2.pdf', '2.png'}
    assert not new_files & {Path(path).name for path in files_on_disk(workdir)}

    rename_forum(fake_moodle, 'Answers')
    if not is_repaired_at_once:
        sync(*configured)
    fake_moodle.ws['mod_forum_get_discussion_posts'] = read
    _, failed = sync(*configured)

    assert failed == []
    on_disk = files_on_disk(workdir)
    assert all(path.startswith('Week 1/Answers/') for path in on_disk)
    assert len(on_disk) == 1 + 3 * len(forum.subjects) + is_known
    assert new_files <= {Path(path).name for path in on_disk}
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_intro_of_a_forum_in_a_renamed_section_leaves_no_current_entry_behind(configured, fake_moodle, forum, workdir):
    sync(*configured)
    pending_notifications(*configured)

    rename_forum(fake_moodle, 'Questions', week='Week 2')
    sync(*configured)

    intros = [
        (Path(file.saved_to).parts[-3], file.deleted)
        for file in pending_notifications(*configured)
        if file.content_filename == 'Forum intro'
    ]
    assert sorted(intros) == [('Week 1', True), ('Week 2', False)]
    assert sum(path.startswith('Week 1/Questions/2') for path in files_on_disk(workdir)) == 9
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def store_as_main_did(configured, names):
    "Archives have one entry of the intro for each name of the forum, and the posts have their first name."
    database = StateRecorder(*configured)
    [intro] = [file for file in changed_files(database.get_stored_files()) if file.content_filename == 'Forum intro']
    for name in names:
        intro.module_name = name
        path = Path(intro.saved_to).parents[1] / name / 'Forum intro.md'
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(name.encode())
        intro.saved_to = str(path)
        database.new_file(intro, 101, 'Linear Algebra')


@pytest.mark.parametrize(('stored', 'kept'), [(['Answers'], b'Answers'), (['Help'], b'Help')])
def test_archive_with_an_intro_for_each_name_keeps_one(configured, fake_moodle, forum, workdir, stored, kept):
    sync(*configured)
    store_as_main_did(configured, stored)

    rename_forum(fake_moodle, 'Answers')
    sync(*configured)

    on_disk = files_on_disk(workdir)
    assert on_disk['Week 1/Answers/Forum intro.md'] == kept
    assert 'Week 1/Questions/Forum intro.md' in on_disk
    assert sum(path.startswith('Week 1/Answers/2') for path in on_disk) == 9
    assert not any('_01' in path for path in on_disk)
    assert_next_syncs_do_nothing(*configured, fake_moodle)
    assert_entries_fit_the_disk(configured, workdir)


def test_failed_new_version_leaves_the_old_one_at_its_place(configured, fake_moodle, course, workdir, monkeypatch):
    course.add(503, course.page)
    sync(*configured)
    course.page_time = MODIFIED + 100
    course.rename(503, 'Renamed')

    async def fail(_task):
        raise OSError('No space left on device')

    with monkeypatch.context() as patch:
        patch.setattr(Task, 'create_html_file', fail)
        _, failed = sync(*configured)

    assert len(failed) == 1
    assert b'Text' in files_on_disk(workdir)['Week 1/Essay/Essay.html']

    sync(*configured)
    assert {'Week 1/Renamed/Renamed.html', 'Week 1/Renamed/Renamed_old.html'} <= set(files_on_disk(workdir))
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_file_that_is_always_skipped_stays_quietly(workdir, fake_moodle, course, configured):
    course.add(501, course.assign)
    sync(*configured)
    configured = load_configured(workdir, fake_moodle, **OPTIONS, always_skip_files=[SHEET_KEY])

    course.rename(501, 'Renamed')
    sync(*configured)

    assert 'Week 1/Essay/sheet.pdf' in files_on_disk(workdir)
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_links_of_a_page_lead_to_the_moved_pictures(configured, fake_moodle, course, workdir):
    course.add(501, course.assign)
    course.add(503, course.page, 'Notes')
    sync(*configured)
    assert b'plot.png' in files_on_disk(workdir)['Week 1/Notes/Notes.html']

    course.rename(503, 'Summary', week='Week 2')
    course.rename(501, 'Renamed')
    sync(*configured)

    assert b'src="plot.png"' in files_on_disk(workdir)['Week 2/Summary/Summary.html']
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_edited_post_that_did_not_arrive_takes_its_old_version_along(
    configured, fake_moodle, forum, workdir, monkeypatch
):
    config, opts = configured
    sync(*configured)
    build_post = forum._post
    forum._post = lambda number: {**build_post(number), **({'message': 'edited'} if number == 1 else {})}

    async def fail(_task):
        raise OSError('No space left on device')

    with monkeypatch.context() as patch:
        patch.setattr(Task, 'create_description', fail)
        _, failed = sync(config, replace(opts, full_sync=True))
    assert len(failed) == 1

    rename_forum(fake_moodle, 'Answers')
    sync(*configured)

    on_disk = files_on_disk(workdir)
    assert all(path.startswith('Week 1/Answers/') for path in on_disk)
    texts = {Path(path).name: text for path, text in on_disk.items() if path.endswith('.md')}
    assert texts['[1] Unknown.md'] == b'edited'
    assert '[1] Unknown_old.md' in texts
    assert len(on_disk) == 11
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_message_names_the_former_name_of_the_activity(configured, fake_moodle, course):
    course.add(501, course.assign, 'Essay &amp; notes')
    course.add(508, course.choice, 'Poll')
    sync(*configured)
    pending_notifications(*configured)
    course.rename(501, 'Renamed')
    course.rename(508, 'Vote')
    sync(*configured)

    [news] = collect_news(StateRecorder(*configured).changes_to_notify(), configured[0])

    places = {(change.state, change.old_place, change.old_name) for change in news.changes}
    assert places == {(State.MOVED, 'Essay & notes', ''), (State.RENAMED, '', 'Poll')}


def test_error_message_that_was_saved_as_an_attachment_is_replaced_in_the_new_folder(
    configured, fake_moodle, forum, workdir
):
    sync(*configured)
    [saved] = workdir.rglob('2.pdf')
    saved.write_text('{"error":"Cannot read file","errorcode":"storedfilecannotread","stacktrace":null}')

    rename_forum(fake_moodle, 'Answers')
    _, failed = sync(*configured)

    assert failed == []
    on_disk = files_on_disk(workdir)
    assert [content for path, content in on_disk.items() if path.endswith('/2.pdf')] == [PDF]
    assert all(path.startswith('Week 1/Answers/') for path in on_disk if path.endswith('/2.pdf'))
    assert_next_syncs_do_nothing(*configured, fake_moodle)


KINDS_WITH_A_FOLDER = {
    501: 'assign',
    502: 'folder',
    503: 'page',
    504: 'book',
    505: 'database',
    506: 'workshop',
    507: 'lesson',
    508: 'package',
    602: 'quiz',
}


@pytest.mark.parametrize(
    'options',
    [
        {'download_descriptions': False},
        {'download_links_in_descriptions': False},
        {'download_descriptions': False, 'download_links_in_descriptions': False},
        dict.fromkeys(OPTIONS, False),
        {'exclude_file_extensions': ['pdf', 'png']},
        {'max_file_size': 1},
    ],
    ids=lambda options: ', '.join(options),
)
def test_no_option_splits_the_folder_of_a_renamed_activity(workdir, configured, fake_moodle, course, options):
    for module_id, kind in KINDS_WITH_A_FOLDER.items():
        course.add(module_id, getattr(course, kind), f'Essay {module_id}')
    sync(*configured)
    configured = load_configured(workdir, fake_moodle, **{**OPTIONS, **options})

    def rename():
        for module_id in KINDS_WITH_A_FOLDER:
            course.rename(module_id, f'Renamed {module_id}')

    assert_rename_moves_all(configured, fake_moodle, workdir, rename)


def test_files_of_an_excluded_section_stay(workdir, configured, fake_moodle, course):
    course.add(501, course.assign)
    sync(*configured)
    before = files_on_disk(workdir)
    options = {'101': {'original_course_name': 'Linear Algebra', 'excluded_sections': [12]}}
    configured = load_configured(workdir, fake_moodle, **OPTIONS, options_of_courses=options)

    course.rename(501, 'Renamed')
    sync(*configured)

    assert files_on_disk(workdir) == before


@pytest.mark.parametrize(('kind', 'option'), [('quiz', 'download_quizzes'), ('lesson', 'download_lessons')])
def test_page_that_is_listed_again_after_the_rename_is_the_same_one(
    workdir, configured, fake_moodle, course, kind, option
):
    course.add(602, getattr(course, kind))
    sync(*configured)
    names = {path.replace('Essay', 'Renamed') for path in files_on_disk(workdir)}
    downloads = len(fake_moodle.downloads)

    course.rename(602, 'Renamed')
    sync(*load_configured(workdir, fake_moodle, **{**OPTIONS, option: False}))
    configured = load_configured(workdir, fake_moodle, **OPTIONS)
    pending_notifications(*configured)
    sync(*configured)

    assert set(files_on_disk(workdir)) == names
    assert pending_notifications(*configured) == []
    assert len(fake_moodle.downloads) == downloads
    assert_next_syncs_do_nothing(*configured, fake_moodle)


@pytest.mark.parametrize(
    ('kind', 'function'), [('quiz', 'mod_quiz_get_attempt_review'), ('lesson', 'mod_lesson_get_pages')]
)
def test_page_that_moodle_refused_during_the_rename_arrives_only_once(
    configured, fake_moodle, course, workdir, kind, function
):
    course.add(602, getattr(course, kind))
    sync(*configured)
    names = {path.replace('Essay', 'Renamed') for path in files_on_disk(workdir)}

    course.rename(602, 'Renamed')
    fake_moodle.ws[function] = {'exception': 'moodle_exception', 'errorcode': 'nopermission', 'message': 'x'}
    sync(*configured)
    course.publish()
    sync(*configured)

    assert set(files_on_disk(workdir)) == names
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_noted_file_of_a_forum_without_a_name_stays_in_its_folder(configured, fake_moodle, forum, workdir):
    address = f'/webservice/pluginfile.php/{forum.attachment(2)}'
    content = fake_moodle.files.pop(address)
    sync(*configured)
    fake_moodle.files[address] = content

    rename_forum(fake_moodle, '')
    sync(*configured)
    [attachment] = [path for path in files_on_disk(workdir) if path.endswith('/2.pdf')]
    assert attachment.startswith('Week 1/Questions/')

    rename_forum(fake_moodle, 'Answers')
    sync(*configured)
    assert all(path.startswith('Week 1/Answers/') for path in files_on_disk(workdir))


def test_entry_with_the_present_name_is_found_with_the_naming_of_the_course(workdir, fake_moodle, forum):
    "Both names give the same folder with restricted names."
    configured = load_configured(workdir, fake_moodle, **OPTIONS, restricted_filenames=True)
    sync(*configured)
    database = StateRecorder(*configured)
    [intro] = [file for file in changed_files(database.get_stored_files()) if file.content_filename == 'Forum intro']
    for name in ('Help me', 'Old'):
        path = Path(intro.saved_to).parents[1] / name.replace(' ', '_') / 'Forum intro.md'
        path.parent.mkdir()
        path.write_bytes(name.encode())
        intro.module_name, intro.saved_to = name, str(path)
        database.new_file(intro, 101, 'Linear Algebra')

    rename_forum(fake_moodle, 'Help_me')
    sync(*configured)

    intros = [
        Path(entry.saved_to)
        for entry in changed_files(StateRecorder(*configured).get_stored_files())
        if entry.content_filename == 'Forum intro'
    ]
    assert [(path.parent.name, path.read_bytes()) for path in intros] == [('Help_me', b'Help me')]


class RecordedQuiz:
    "A review with pictures, files of the student and all feedback, as a real Moodle sent it"

    module_id = 602
    page = 'attempt 4 finished'

    def __init__(self, site):
        self.site = site
        self.attempt = attempt(4, 'finished')
        self.complete = load_recorded('quiz_with_feedback', site)
        self.complete['questions'][0]['responsefileareas'] = answered_question(site, 4, 'proof.pdf')[
            'responsefileareas'
        ]
        self.show_all()

    def build(self, module_id, name):
        add_quiz(self.site, self.attempt, name=name, intro='<p>Quiz</p>')
        return {'id': module_id, 'name': name, 'modname': 'quiz'}

    def show_all(self):
        self.site.ws[REVIEW] = self.complete

    def hide_feedback(self):
        self.site.ws[REVIEW] = test_quiz_review.without(self.complete, *test_quiz_review.HIDDEN_UNTIL_THE_END)

    def set_new_time(self):
        self.attempt['timemodified'] += 100

    def refuse(self):
        self.site.ws[REVIEW] = moodle_error('attempterror', 'Not now')

    def act_as_older_version(self, patch):
        patch.setattr(quiz, 'describe_parts', lambda _parts: '')
        patch.setattr(quiz, 'list_files', lambda *_args: [])


class RecordedLesson:
    "Two attempts with pictures, answers and feedback, as a real Moodle sent them"

    module_id = 502
    page = 'feedback'

    def __init__(self, site):
        self.site = site
        self.attempts = load_recorded('lesson', site)
        self.show_all()

    def build(self, module_id, name):
        test_lesson_feedback.set_settings(self.site, name=name, intro='<p>Lesson</p>', feedback=True, review=False)
        return {'id': module_id, 'name': name, 'modname': 'lesson'}

    def show_all(self):
        test_lesson_feedback.answer_about_attempts(self.site, self.attempts)
        self._set_sent(0, 1)

    def hide_feedback(self):
        self._set_sent(1, 0)

    def _set_sent(self, old, new):
        "Whether the teacher has sent the comments to the essays"
        for answer in self.attempts[0]['questions']['attempts']:
            answer['useranswer'] = answer['useranswer'].replace(f's:4:"sent";i:{old}', f's:4:"sent";i:{new}')

    def set_new_time(self):
        self.attempts[0]['attempt']['userstats']['completed'] = 2_000_000_000

    def refuse(self):
        self.site.ws[test_lesson_feedback.USER_ATTEMPT] = moodle_error('unknownerror', 'Not now')

    def act_as_older_version(self, patch):
        async def get_nothing(*_args):
            return []

        patch.setattr(LessonMod, '_get_feedback_files', get_nothing)


@pytest.fixture(params=[RecordedQuiz, RecordedLesson], ids=['quiz', 'lesson'])
def recorded(request, fake_moodle, course):
    activity = request.param(fake_moodle)
    course.add(activity.module_id, activity.build)
    return activity


def describe_files(workdir, name):
    """
    Pictures of one name get numbers in the order in which they arrive or move. So this has the paths without the
    number, and the pages with the content of each picture in place of its address.
    """
    result = []
    [root] = workdir.glob('Linear*')
    for path in root.rglob('*'):
        if path.is_file():
            content = path.read_bytes()
            if path.suffix == '.html':
                assert_shows_everything_offline(path)
                content = re.sub(
                    r'src="(?!data:)([^"]*)"',
                    lambda found, page=path: str((page.parent / unquote(found[1])).read_bytes()),
                    content.decode(),
                )
            where = path.relative_to(root).as_posix().replace(name, 'NAME')
            result.append((re.sub(r'_\d\d(?=\.\w+$)', '', where), str(content)))
    return sorted(result)


def assert_recorded_files_move(configured, site, course, workdir, recorded, old='Essay', new='Renamed'):
    naming = configured[0].get_file_naming()
    old_name, new_name = (naming.to_valid_name(name, is_file=False) for name in (old, new))
    before = describe_files(workdir, old_name)
    pending_notifications(*configured)
    downloads = len(site.downloads)

    course.rename(recorded.module_id, new)
    _, failed = sync(*configured)

    assert failed == []
    assert describe_files(workdir, new_name) == before
    moved = pending_notifications(*configured)
    assert (states_of(moved), len(moved), len(site.downloads)) == ({'moved'}, len(before), downloads)
    assert_next_syncs_do_nothing(*configured, site)
    assert_entries_fit_the_disk(configured, workdir)


def paths_of_old_versions(workdir):
    return [path for path in files_on_disk(workdir) if '_old' in path]


@pytest.mark.parametrize('is_restricted', [False, True])
@pytest.mark.parametrize(('old', 'new'), [('Essay', 'Renamed'), ('Essay', 'More (feedback)'), ('My feedback', 'Other')])
def test_pages_with_pictures_and_feedback_move_once(workdir, fake_moodle, course, recorded, old, new, is_restricted):
    configured = load_configured(workdir, fake_moodle, **OPTIONS, restricted_filenames=is_restricted)
    course.rename(recorded.module_id, old)
    sync(*configured)

    assert_recorded_files_move(configured, fake_moodle, course, workdir, recorded, old, new)


def test_new_feedback_and_new_name_at_once(configured, fake_moodle, course, workdir, recorded):
    recorded.hide_feedback()
    sync(*configured)
    before = describe_files(workdir, 'Essay')
    [page_before] = [
        content for path, content in files_on_disk(workdir).items() if path.endswith(f'{recorded.page}).html')
    ]
    pending_notifications(*configured)

    recorded.show_all()
    course.rename(recorded.module_id, 'Renamed')
    _, failed = sync(*configured)

    assert failed == []
    on_disk = files_on_disk(workdir)
    assert all(path.startswith('Week 1/Renamed/') for path in on_disk)
    [old_page] = paths_of_old_versions(workdir)
    assert on_disk[old_page] == page_before
    after = describe_files(workdir, 'Renamed')
    changed = [path for path, _ in set(before) - set(after)]
    assert len(changed) == 1
    assert recorded.page in changed[0]
    reported = pending_notifications(*configured)
    assert [recorded.page in file.content_filename for file in reported if file.modified] == [True]
    assert 'deleted' not in states_of(reported)
    assert_next_syncs_do_nothing(*configured, fake_moodle)
    assert_entries_fit_the_disk(configured, workdir)


def test_new_time_and_new_name_at_once_keep_one_old_version(configured, fake_moodle, course, workdir, recorded):
    sync(*configured)
    before = describe_files(workdir, 'Essay')
    pending_notifications(*configured)

    recorded.set_new_time()
    course.rename(recorded.module_id, 'Renamed')
    _, failed = sync(*configured)

    assert failed == []
    [old_page] = paths_of_old_versions(workdir)
    assert old_page.startswith('Week 1/Renamed/Renamed')
    after = [path for path, _ in describe_files(workdir, 'Renamed') if '_old' not in path]
    assert after == [path for path, _ in before]
    assert states_of(pending_notifications(*configured)) == {'modified', 'moved'}
    assert_next_syncs_do_nothing(*configured, fake_moodle)
    assert_entries_fit_the_disk(configured, workdir)


def test_old_version_from_before_the_rename_still_shows_its_pictures(
    configured, fake_moodle, course, workdir, recorded
):
    "It stays in the old folder, and the pictures go to the new one."
    recorded.hide_feedback()
    sync(*configured)
    recorded.show_all()
    sync(*configured)
    [old_path] = paths_of_old_versions(workdir)
    old_version = dict(describe_files(workdir, 'NO NAME'))[old_path]

    course.rename(recorded.module_id, 'Renamed')
    sync(*configured)

    assert paths_of_old_versions(workdir) == [old_path]
    assert dict(describe_files(workdir, 'NO NAME'))[old_path] == old_version
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_pages_that_moodle_does_not_list_move_with_their_pictures(configured, fake_moodle, course, workdir, recorded):
    sync(*configured)
    recorded.refuse()

    assert_recorded_files_move(configured, fake_moodle, course, workdir, recorded)

    recorded.show_all()
    assert_next_syncs_do_nothing(*configured, fake_moodle)


@pytest.mark.parametrize('recorded', [RecordedQuiz], indirect=True)
def test_pictures_of_hidden_feedback_move_with_the_page(configured, fake_moodle, course, workdir, recorded):
    sync(*configured)
    recorded.hide_feedback()

    assert_recorded_files_move(configured, fake_moodle, course, workdir, recorded)


def test_pages_with_pictures_move_while_their_option_is_off(configured, fake_moodle, course, workdir, recorded):
    sync(*configured)
    switched_off = {**OPTIONS, 'download_quizzes': False, 'download_lessons': False}

    assert_recorded_files_move(
        load_configured(workdir, fake_moodle, **switched_off), fake_moodle, course, workdir, recorded
    )

    assert_next_syncs_do_nothing(*load_configured(workdir, fake_moodle, **OPTIONS), fake_moodle)


def test_page_of_an_older_version_gets_its_new_files_in_the_new_folder(
    configured, fake_moodle, course, workdir, recorded, monkeypatch
):
    with monkeypatch.context() as patch:
        recorded.act_as_older_version(patch)
        sync(*configured)
    paths_before = {path.replace('Essay', 'Renamed') for path in files_on_disk(workdir)}
    pending_notifications(*configured)

    course.rename(recorded.module_id, 'Renamed')
    _, failed = sync(*configured)

    assert failed == []
    paths = set(files_on_disk(workdir))
    assert paths_before < paths
    assert all(path.startswith('Week 1/Renamed/') for path in paths)
    assert paths_of_old_versions(workdir) == []
    describe_files(workdir, 'Renamed')
    assert states_of(pending_notifications(*configured)) == {'moved', 'new'}
    assert_next_syncs_do_nothing(*configured, fake_moodle)
    assert_entries_fit_the_disk(configured, workdir)


def test_new_name_and_new_section_keep_all_pages_apart(configured, fake_moodle, course, workdir, recorded):
    sync(*configured)
    before = describe_files(workdir, 'Week 1/Essay')

    course.rename(recorded.module_id, 'Renamed', week='Week 2')
    _, failed = sync(*configured)

    assert failed == []
    after = describe_files(workdir, 'Week 2/Renamed')
    pages = [(path, content) for path, content in before if path.endswith('.html')]
    assert [(path, content) for path, content in after if path.endswith('.html')] == [
        (path.replace('Essay', 'Renamed'), content) for path, content in pages
    ]
    assert_next_syncs_do_nothing(*configured, fake_moodle)


def test_only_the_pages_move_without_a_folder_and_still_show_their_pictures(workdir, fake_moodle, course, recorded):
    configured = load_flat(workdir, fake_moodle)
    sync(*configured)
    before = describe_files(workdir, 'Essay')
    pending_notifications(*configured)

    course.rename(recorded.module_id, 'Renamed')
    _, failed = sync(*configured)

    assert failed == []
    assert describe_files(workdir, 'Renamed') == before
    moved = pending_notifications(*configured)
    assert states_of(moved) == {'moved'}
    assert len(moved) == sum(path.endswith('.html') for path, _ in before)
    assert_next_syncs_do_nothing(*configured, fake_moodle)
