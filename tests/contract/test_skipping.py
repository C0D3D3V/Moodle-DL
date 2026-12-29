"""
Skipping files works the same for each front end that can do it. The command line only applies what is in config.json.
"""

import json

import pytest

from tests.conftest import run_cli, write_config
from tests.contract.test_sync import names_of_entries
from tests.fake_forum import Forum
from tests.fake_moodle import resource_module, section

ALL_FILES = {'1.pdf', '1.png', '[1] Unknown', '2.pdf', '2.png', '[2] Unknown'}
# An attachment whose post arrives, and a post whose attachment arrives
SKIPPED = {'1.pdf', '[2] Unknown'}


@pytest.fixture
def forum(fake_moodle):
    return Forum(fake_moodle, 2)


@pytest.fixture
def config_path(forum, workdir, fake_moodle):
    return write_config(workdir, fake_moodle, download_forums=True, language='en')


def entries_in_the_config(config_path) -> list[str]:
    return json.loads(config_path.read_text(encoding='utf-8')).get('always_skip_files', [])


def test_files_of_posts_that_were_skipped_this_time_arrive_with_the_next_sync(way_to_skip, config_path, workdir):
    way_to_skip.sync_without(SKIPPED, always=False)
    while_skipped = set(names_of_entries(workdir))
    way_to_skip.sync()

    assert while_skipped == ALL_FILES - SKIPPED
    assert set(names_of_entries(workdir)) == ALL_FILES
    assert entries_in_the_config(config_path) == []


def test_files_of_posts_that_are_always_skipped_arrive_only_after_they_were_restored(way_to_skip, config_path, workdir):
    way_to_skip.sync_without(SKIPPED, always=True)
    entries = entries_in_the_config(config_path)
    way_to_skip.sync()
    of_the_command_line = run_cli('--path', str(workdir))
    while_skipped = set(names_of_entries(workdir))

    way_to_skip.stop_skipping(SKIPPED)
    way_to_skip.sync()

    assert len(set(entries)) == 2
    assert of_the_command_line.returncode == 0
    assert while_skipped == ALL_FILES - SKIPPED
    assert set(names_of_entries(workdir)) == ALL_FILES
    assert entries_in_the_config(config_path) == []


def test_an_old_entry_without_a_type_can_be_restored(way_to_skip, workdir, fake_moodle):
    url = fake_moodle.add_file('8/mod_resource/content/1/sheet.pdf', b'%PDF')
    fake_moodle.add_course(
        202, 'Analysis', [section(21, 'Week 1', [resource_module(701, 'Sheet', url, 'sheet.pdf', 4, 1)])]
    )
    of_another_file = '202::999::/::other.pdf'
    config_path = write_config(
        workdir, fake_moodle, always_skip_files=['202::701::/::sheet.pdf', of_another_file], language='en'
    )
    way_to_skip.sync()
    while_skipped = names_of_entries(workdir)

    way_to_skip.stop_skipping({'sheet.pdf'})
    way_to_skip.sync()

    assert while_skipped == []
    assert names_of_entries(workdir) == ['sheet.pdf']
    assert entries_in_the_config(config_path) == [of_another_file]
