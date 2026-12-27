"""Fetch and download against the fake Moodle site, the way `moodle-dl` runs without a GUI."""

import asyncio
import json
import threading

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.file_comparison import files_have_same_path
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.types import DownloadStatus, File
from tests.conftest import changed_files, load_configured, sync
from tests.fake_moodle import resource_module, section

PDF = b'%PDF-1.4 lecture slides\n'


class LockThatNeverWaits:
    "Raises after a second where a real lock would wait forever, so a test ends instead of hanging."

    def __init__(self):
        self.lock = threading.Lock()

    def __enter__(self):
        if not self.lock.acquire(timeout=1):
            raise RuntimeError('The lock was never released')

    def __exit__(self, *_):
        self.lock.release()


def status_with_lock_that_never_waits():
    status = DownloadStatus()
    status.lock = LockThatNeverWaits()
    return status


def add_lecture_course(site):
    url = site.add_file('42/mod_resource/content/1/slides01.pdf', PDF)
    site.add_course(
        101,
        'Linear Algebra',
        [section(11, 'Week 1', [resource_module(501, 'Lecture 01', url, 'slides01.pdf', len(PDF), 1_700_000_000)])],
    )


def test_fetch_state_reports_a_new_file(configured, fake_moodle):
    config, opts = configured
    add_lecture_course(fake_moodle)

    changes = asyncio.run(MoodleService(config, opts).fetch_state(StateRecorder(config, opts)))

    assert [course.fullname for course in changes] == ['Linear Algebra']
    assert [file.content_filename for file in changed_files(changes)] == ['slides01.pdf']


def test_sync_downloads_into_course_and_section_folders(configured, fake_moodle, workdir):
    config, opts = configured
    add_lecture_course(fake_moodle)

    _, failed = sync(config, opts)

    assert failed == []
    assert (workdir / 'Linear Algebra' / 'Week 1' / 'slides01.pdf').read_bytes() == PDF


def test_second_sync_without_changes_downloads_nothing(configured, fake_moodle):
    config, opts = configured
    add_lecture_course(fake_moodle)
    sync(config, opts)

    changes, failed = sync(config, opts)

    assert changed_files(changes) == []
    assert failed == []


def add_assignment_with_feedback_and_lesson(site):
    modules = [
        {'id': 502, 'name': 'Essay', 'modname': 'assign'},
        {'id': 503, 'name': 'Vectors', 'modname': 'lesson'},
    ]
    site.course_contents[101][0]['modules'] += modules
    site.ws['mod_assign_get_assignments'] = {
        'courses': [{'id': 101, 'assignments': [{'id': 3, 'cmid': 502, 'name': 'Essay', 'intro': ''}]}]
    }
    site.ws['mod_assign_get_submission_status'] = {'feedback': {'gradefordisplay': '80 / 100', 'gradeddate': 1}}
    site.ws['mod_assign_get_submissions'] = {'assignments': []}
    site.ws['mod_lesson_get_lessons_by_courses'] = {
        'lessons': [{'id': 4, 'course': 101, 'coursemodule': 503, 'name': 'Vectors', 'intro': ''}]
    }
    site.ws['mod_lesson_get_user_attempt'] = {'answerpages': [{'page': {'id': 1, 'lessonid': 4}}]}
    site.ws['mod_lesson_get_page_data'] = {'pagecontent': 'First page'}
    site.ws['mod_lesson_get_lesson_access_information'] = {'attemptscount': 0, 'firstpageid': 1}
    site.ws['mod_lesson_get_questions_attempts'] = {'attempts': []}
    site.ws['mod_lesson_get_content_pages_viewed'] = {'pages': []}
    site.ws['mod_lesson_get_user_timers'] = {'timers': [{'id': 1}]}


def test_sync_only_calls_read_only_web_service_functions(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle, download_submissions=True, download_lessons=True)
    add_lecture_course(fake_moodle)
    add_assignment_with_feedback_and_lesson(fake_moodle)

    sync(config, opts)
    first_calls = [call['wsfunction'] for call in fake_moodle.calls]
    fake_moodle.calls.clear()
    sync(config, opts)
    second_calls = [call['wsfunction'] for call in fake_moodle.calls]

    called = {*first_calls, *second_calls}
    writing = {name for name in called if '_view_' in name or name.split('_')[-1] in {'view', 'submit', 'save'}}
    assert writing == set()
    allowed_once = {'mod_assign_get_submission_status', 'mod_lesson_get_page_data'}
    assert allowed_once <= set(first_calls)
    assert allowed_once.isdisjoint(second_calls)


def test_file_that_can_not_be_saved_in_the_database_does_not_stop_the_others(
    configured, fake_moodle, workdir, monkeypatch
):
    config, opts = configured
    modules = []
    for number in (1, 2):
        filename = f'slides{number}.pdf'
        url = fake_moodle.add_file(f'42/mod_resource/content/{number}/{filename}', PDF)
        modules.append(resource_module(500 + number, 'Lecture', url, filename, len(PDF), 1_700_000_000 + number))
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', modules)])
    get_map = File.getMap
    # The database rejects a missing URL
    monkeypatch.setattr(
        File,
        'getMap',
        lambda file: {**get_map(file), **({'content_fileurl': None} if file.content_filename == 'slides1.pdf' else {})},
    )
    monkeypatch.setattr('moodle_dl.downloader.download_service.DownloadStatus', status_with_lock_that_never_waits)

    _, failed = sync(config, opts)

    assert [task.file.content_filename for task in failed] == ['slides1.pdf']
    assert [path.name for path in (workdir / 'Linear Algebra' / 'Week 1').iterdir()] == ['slides2.pdf']
    stored = [
        file.content_filename for course in StateRecorder(config, opts).get_stored_files() for file in course.files
    ]
    assert stored == ['slides2.pdf']


def test_lone_surrogates_in_a_moodle_response_do_not_stop_the_sync(configured, fake_moodle):
    config, opts = configured
    url = fake_moodle.add_file('42/mod_resource/content/1/slides.pdf', PDF)
    module = resource_module(501, 'Lecture', url, 'slides \ud800.pdf', len(PDF), 1_700_000_000)
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week \ud800 1', [module])])

    changes, failed = sync(config, opts)
    second_changes, _ = sync(config, opts)

    assert failed == []
    assert [file.section_name for file in changed_files(changes)] == ['Week ? 1']
    assert changed_files(second_changes) == []


def test_invalid_url_in_a_section_summary_does_not_stop_the_sync(configured, fake_moodle, workdir):
    config, opts = configured
    add_lecture_course(fake_moodle)
    fake_moodle.course_contents[101][0]['summary'] = '<a href="http://[broken">Link</a>'

    _, failed = sync(config, opts)

    assert failed == []
    assert (workdir / 'Linear Algebra' / 'Week 1' / 'slides01.pdf').read_bytes() == PDF


@pytest.mark.parametrize('address', [17, None, ['x']])
def test_file_address_of_a_wrong_type_costs_only_this_file(configured, fake_moodle, workdir, address):
    config, opts = configured
    add_lecture_course(fake_moodle)
    sync(config, opts)
    broken = resource_module(502, 'Broken', address, 'a.pdf', 1, 1)
    new_url = fake_moodle.add_file('42/mod_resource/content/1/new.pdf', PDF)
    new = resource_module(503, 'New', new_url, 'new.pdf', len(PDF), 1_700_000_001)
    fake_moodle.course_contents[101][0]['modules'] += [broken, new]

    _, failed = sync(config, opts)

    assert [task.file.content_filename for task in failed] == ['a.pdf']
    assert (workdir / 'Linear Algebra' / 'Week 1' / 'new.pdf').read_bytes() == PDF


def test_filename_of_a_wrong_type_can_be_compared():
    current, stored = (
        File(
            module_id=1,
            section_name='Week 1',
            section_id=11,
            module_name='Notes',
            content_filepath='/',
            content_filename=filename,
            content_fileurl='',
            content_filesize=1,
            content_timemodified=1,
            module_modname='resource',
            content_type='file',
            content_isexternalfile=False,
        )
        for filename in (17, '17')
    )

    assert not files_have_same_path(current, stored)


def test_lone_surrogate_in_a_book_chapter_does_not_stop_the_table_of_contents(fake_moodle, workdir):
    config, opts = load_configured(workdir, fake_moodle, download_books=True)
    toc = json.dumps([{'title': 'Chapter \ud800', 'href': '1/index.html', 'level': 0, 'subitems': []}])
    structure = {'type': 'content', 'filename': 'structure', 'filepath': '/', 'filesize': 0, 'content': toc}
    book = {'id': 700, 'instance': 1, 'name': 'Book', 'modname': 'book', 'contents': [structure]}
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [book])])
    fake_moodle.ws['mod_book_get_books_by_courses'] = {
        'books': [{'id': 1, 'course': 101, 'coursemodule': 700, 'name': 'Book', 'intro': ''}]
    }

    _, failed = sync(config, opts)

    assert failed == []
    (toc_path,) = workdir.rglob('Table of Contents.html')
    assert 'Chapter ?' in toc_path.read_text(encoding='utf-8')
