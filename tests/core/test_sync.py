"""Fetch and download against the fake Moodle site, the way `moodle-dl` runs without a GUI."""

import asyncio
import threading

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.types import DownloadStatus, File
from tests.conftest import changed_files, sync
from tests.fake_moodle import resource_module, section

PDF = b'%PDF-1.4 lecture slides\n'


class LockThatNeverWaits:
    "Raises after a second where a real lock would wait forever, so a test ends instead of hanging."

    def __init__(self):
        self.lock = threading.Lock()

    def acquire(self):
        if not self.lock.acquire(timeout=1):
            raise RuntimeError('The lock was never released')

    def release(self):
        self.lock.release()

    def __enter__(self):
        self.acquire()

    def __exit__(self, *_):
        self.release()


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


def test_sync_only_calls_read_only_web_service_functions(configured, fake_moodle):
    config, opts = configured
    add_lecture_course(fake_moodle)

    sync(config, opts)

    called = {call['wsfunction'] for call in fake_moodle.calls}
    writing = {name for name in called if '_view_' in name or name.split('_')[-1] in {'view', 'submit', 'save'}}
    assert writing == set()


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
