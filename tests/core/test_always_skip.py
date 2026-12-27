"""Files in always_skip_files are left out of a sync, but stay visible to a preview that can restore them."""

import asyncio

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.moodle_service import MoodleService
from tests.conftest import changed_files, sync
from tests.core.test_sync import add_lecture_course

SLIDES_KEY = '101::501::file::/::slides01.pdf'
SLIDES_KEY_WITHOUT_TYPE = '101::501::/::slides01.pdf'


@pytest.mark.parametrize('entry', [SLIDES_KEY, SLIDES_KEY_WITHOUT_TYPE])
def test_skipped_file_is_not_downloaded_until_it_is_restored(configured, fake_moodle, workdir, entry):
    config, opts = configured
    add_lecture_course(fake_moodle)
    target = workdir / 'Linear Algebra' / 'Week 1' / 'slides01.pdf'

    config.set_property('always_skip_files', [entry])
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


@pytest.mark.parametrize(
    ('entry', 'remaining'),
    [
        ('101::501::description::/::slides01.pdf', 'file'),
        (SLIDES_KEY, 'description'),
        (SLIDES_KEY_WITHOUT_TYPE, 'description'),
    ],
)
def test_a_description_and_a_file_of_the_same_name_are_skipped_separately(configured, fake_moodle, entry, remaining):
    config, opts = configured
    add_lecture_course(fake_moodle)
    module = fake_moodle.course_contents[101][0]['modules'][0]
    module.update(name='slides01.pdf', description='<p>Read this first</p>')
    config.set_property('download_descriptions', True)
    config.set_property('always_skip_files', [entry])

    changes, _ = sync(config, opts)

    assert [file.content_type for file in changed_files(changes)] == [remaining]


def test_entry_without_type_still_skips_a_description(configured, fake_moodle):
    config, opts = configured
    add_lecture_course(fake_moodle)
    fake_moodle.course_contents[101][0]['modules'][0]['description'] = '<p>Read this first</p>'
    config.set_property('download_descriptions', True)
    config.set_property('always_skip_files', ['101::501::/::Lecture 01'])

    changes, _ = sync(config, opts)

    assert [file.content_type for file in changed_files(changes)] == ['file']
