"""What the archive offers for a new download or for deletion, and what then happens to it, is the same in every way."""

import json

import pytest

from tests.conftest import write_config
from tests.contract.test_sync import names_of_entries, saved_files
from tests.fake_forum import Forum
from tests.fake_moodle import resource_module, section

SHEET = 'Analysis/Week 1/sheet.pdf'
NOTES = 'Analysis/Week 1/notes.pdf'


def publish(site, version: int) -> None:
    modules = []
    for module_id, name in ((701, 'sheet.pdf'), (702, 'notes.pdf')):
        content = b'%PDF ' + b'x' * version
        url = site.add_file(f'{module_id}/mod_resource/content/1/{name}', content)
        modules.append(resource_module(module_id, name, url, name, len(content), version))
    site.course_contents[202] = [section(21, 'Week 1', modules)]


@pytest.fixture
def config_path(workdir, fake_moodle):
    fake_moodle.add_course(202, 'Analysis', [])
    publish(fake_moodle, 1)
    return write_config(workdir, fake_moodle, language='en')


def test_a_missing_file_is_downloaded_again_only_if_the_user_wants_it(way, config_path, workdir):
    way.sync()
    (workdir / SHEET).unlink()
    (workdir / NOTES).unlink()
    way.sync()
    after_a_sync = set(saved_files(workdir))

    offered = way.missing_files()
    way.download_again('sheet.pdf')
    entries_after_the_choice = names_of_entries(workdir)
    way.sync()

    assert after_a_sync == set()
    assert offered == {'Analysis': ['notes.pdf', 'sheet.pdf']}
    assert entries_after_the_choice == ['notes.pdf']
    assert set(saved_files(workdir)) == {SHEET}
    assert way.missing_files() == {'Analysis': ['notes.pdf']}


def test_only_old_copies_are_deleted(way, config_path, workdir, fake_moodle):
    way.sync()
    publish(fake_moodle, 2)
    way.sync()
    with_old_copies = set(saved_files(workdir))
    own_file = workdir / 'Analysis' / 'Week 1' / 'my_old.pdf'
    own_file.write_bytes(b'notes of the student')

    way.delete_all_old_files()

    folder = 'Analysis/Week 1'
    assert with_old_copies == {SHEET, NOTES, f'{folder}/sheet_old.pdf', f'{folder}/notes_old.pdf'}
    assert set(saved_files(workdir)) == {SHEET, NOTES, f'{folder}/my_old.pdf'}
    assert saved_files(workdir)[SHEET] == b'%PDF xx'
    assert sorted(names_of_entries(workdir)) == ['notes.pdf', 'sheet.pdf']


def test_nothing_is_offered_that_is_switched_off(way, workdir, fake_moodle):
    Forum(fake_moodle, 1)
    for course_id, name in ((202, 'Analysis'), (203, 'Statistics')):
        url = fake_moodle.add_file(f'{course_id}/mod_resource/content/1/sheet.pdf', b'%PDF')
        module = resource_module(course_id, 'Sheet', url, 'sheet.pdf', 4, 1)
        fake_moodle.add_course(course_id, name, [section(course_id, 'Week 1', [module])])
    config_path = write_config(workdir, fake_moodle, download_forums=True, language='en')
    way.sync()
    for path in saved_files(workdir):
        (workdir / path).unlink()
    before = way.missing_files()
    entries_before = names_of_entries(workdir)

    config = json.loads(config_path.read_text(encoding='utf-8'))
    config_path.write_text(json.dumps(config | {'download_forums': False, 'dont_download_course_ids': [203]}))

    assert {course: len(names) for course, names in before.items()} == {
        'Linear Algebra': 3,
        'Analysis': 1,
        'Statistics': 1,
    }
    assert way.missing_files() == {'Analysis': ['sheet.pdf']}
    assert names_of_entries(workdir) == entries_before


def test_courses_keep_their_letters_in_the_list(way, workdir, fake_moodle):
    url = fake_moodle.add_file('701/mod_resource/content/1/sheet.pdf', b'%PDF')
    module = resource_module(701, 'Sheet', url, 'sheet.pdf', 4, 1)
    fake_moodle.add_course(202, '\u00dcbungen', [section(21, 'Week 1', [module])])
    write_config(workdir, fake_moodle, language='en')
    way.sync()
    for path in saved_files(workdir):
        (workdir / path).unlink()

    write_config(workdir, fake_moodle, language='en', restricted_filenames=True)

    assert way.missing_files() == {'\u00dcbungen': ['sheet.pdf']}
