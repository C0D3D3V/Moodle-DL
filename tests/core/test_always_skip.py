"""Files in always_skip_files are left out of a sync, but stay visible to a preview that can restore them."""

import asyncio

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.moodle_service import MoodleService
from tests.core.test_sync import add_lecture_course, changed_files, sync

SLIDES_KEY = '101::501::/::slides01.pdf'


def test_skipped_file_is_not_downloaded_until_it_is_restored(configured, fake_moodle, workdir):
    config, opts = configured
    add_lecture_course(fake_moodle)
    target = workdir / 'Linear Algebra' / 'Week 1' / 'slides01.pdf'

    config.set_property('always_skip_files', [SLIDES_KEY])
    skipped_changes, _ = sync(config, opts)
    assert skipped_changes == []
    assert not target.exists()

    config.set_property('always_skip_files', [])
    sync(config, opts)
    assert target.exists()


def test_preview_can_still_see_skipped_files(configured, fake_moodle):
    config, opts = configured
    add_lecture_course(fake_moodle)
    config.set_property('always_skip_files', [SLIDES_KEY])

    changes = asyncio.run(
        MoodleService(config, opts).fetch_state(StateRecorder(config, opts), keep_always_skipped=True)
    )

    assert [file.content_filename for file in changed_files(changes)] == ['slides01.pdf']


def test_deletion_of_a_skipped_file_is_still_recorded(configured, fake_moodle):
    config, opts = configured
    add_lecture_course(fake_moodle)
    sync(config, opts)
    config.set_property('always_skip_files', [SLIDES_KEY])
    fake_moodle.course_contents[101][0]['modules'] = []

    first, _ = sync(config, opts)
    second, _ = sync(config, opts)

    assert [file.deleted for file in changed_files(first)] == [True]
    assert changed_files(second) == []


@pytest.mark.parametrize('value', ['101::501::/::slides01.pdf', [1, 2], {'a': 1}])
def test_malformed_list_is_reported_and_the_sync_goes_on(configured, fake_moodle, caplog, value):
    config, opts = configured
    add_lecture_course(fake_moodle)
    config.set_property('always_skip_files', value)

    changes, failed = sync(config, opts)

    assert len(changed_files(changes)) == 1
    assert failed == []
    assert 'always_skip_files' in caplog.text
