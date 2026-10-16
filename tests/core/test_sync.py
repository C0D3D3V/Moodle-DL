"""Fetch and download against the fake Moodle site, the way `moodle-dl` runs without a GUI."""

import asyncio

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.moodle.moodle_service import MoodleService
from tests.fake_moodle import resource_module, section

PDF = b'%PDF-1.4 lecture slides\n'


def add_lecture_course(site):
    url = site.add_file('42/mod_resource/content/1/slides01.pdf', PDF)
    site.add_course(
        101,
        'Linear Algebra',
        [section(11, 'Week 1', [resource_module(501, 'Lecture 01', url, 'slides01.pdf', len(PDF), 1_700_000_000)])],
    )


def sync(config, opts):
    database = StateRecorder(config, opts)
    changes = asyncio.run(MoodleService(config, opts).fetch_state(database))
    downloader = DownloadService(changes, config, opts, database)
    downloader.run()
    return changes, downloader.get_failed_tasks()


def changed_files(changes):
    return [file for course in changes for file in course.files]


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


def test_sync_only_calls_read_only_web_service_functions(configured, fake_moodle):
    config, opts = configured
    add_lecture_course(fake_moodle)

    sync(config, opts)

    called = {call['wsfunction'] for call in fake_moodle.calls}
    writing = {name for name in called if '_view_' in name or name.split('_')[-1] in {'view', 'submit', 'save'}}
    assert writing == set()
