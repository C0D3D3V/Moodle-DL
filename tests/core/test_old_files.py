"""Deleting old versions: nothing current is lost, and what stays on disk is offered again."""

import os
import shutil
from pathlib import Path

import pytest

from moodle_dl.cli import database_manager
from moodle_dl.core.archive import DeletionResult, delete_old_files, load_old_files
from moodle_dl.core.session import Session
from moodle_dl.database import StateRecorder
from tests.conftest import changed_files, sync
from tests.fake_moodle import resource_module, section


@pytest.fixture
def folder(workdir):
    return workdir / 'Linear Algebra' / 'Week 1'


def save_versions(site, configured, count, course='Linear Algebra'):
    for number in range(count):
        content = b'x' * (number + 1)
        url = site.add_file('42/mod_resource/content/1/notes.pdf', content)
        site.ws['core_enrol_get_users_courses'] = []
        module = resource_module(501, 'Notes', url, 'notes.pdf', len(content), number)
        site.add_course(101, course, [section(11, 'Week 1', [module])])
        sync(*configured)
    return StateRecorder(*configured)


def delete(configured, files) -> DeletionResult:
    config, opts = configured
    return delete_old_files(Session(opts, config), files)


def offered(database):
    return {Path(file.saved_to).name: file for file in changed_files(database.get_old_files())}


def test_courses_keep_their_letters_in_the_list(fake_moodle, configured):
    config, opts = configured
    database = save_versions(fake_moodle, configured, 2, course='\u00dcbungen')
    config.set_property('restricted_filenames', True)

    [course] = load_old_files(Session(opts, config))

    assert course.fullname == '\u00dcbungen'
    assert set(offered(database)) == {'notes_old.pdf'}


@pytest.mark.parametrize('deleted', ['notes_old.pdf', 'notes_old_01.pdf', 'notes_old_02.pdf'])
def test_other_old_versions_are_still_offered(fake_moodle, configured, folder, deleted):
    database = save_versions(fake_moodle, configured, 4)
    all_names = {'notes_old.pdf', 'notes_old_01.pdf', 'notes_old_02.pdf'}
    assert set(offered(database)) == all_names

    delete(configured, [offered(database)[deleted]])

    assert set(offered(database)) == all_names - {deleted}
    assert not (folder / deleted).exists()


def test_file_that_can_not_be_deleted_is_offered_again(fake_moodle, configured, folder, monkeypatch):
    database = save_versions(fake_moodle, configured, 3)
    remove = os.remove

    def fail_for_open_file(path):
        if path.endswith('notes_old.pdf'):
            raise PermissionError('the file is in use')
        remove(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, 'remove', fail_for_open_file)
        result = delete(configured, list(offered(database).values()))

    assert result == (1, 1, 1)
    assert list(offered(database)) == ['notes_old.pdf']

    delete(configured, list(offered(database).values()))

    assert [path.name for path in folder.iterdir()] == ['notes.pdf']


def test_file_that_moodle_no_longer_lists_is_not_old(fake_moodle, configured, folder):
    database = save_versions(fake_moodle, configured, 2)
    (old_file,) = offered(database).values()
    fake_moodle.course_contents[101] = [section(11, 'Week 1', [])]
    sync(*configured)
    old_file.saved_to = str(folder / 'notes.pdf')
    database.store_new_path(old_file)

    assert offered(database) == {}

    delete(configured, [old_file])

    assert (folder / 'notes.pdf').exists()


def test_old_files_of_a_missing_drive_are_offered_again(fake_moodle, configured, folder, workdir):
    database = save_versions(fake_moodle, configured, 2)
    shutil.move(folder.parent, workdir / 'away')

    result = delete(configured, list(offered(database).values()))
    shutil.move(workdir / 'away', folder.parent)

    assert result == (0, 0, 1)
    assert list(offered(database)) == ['notes_old.pdf']


def test_command_line_says_what_was_deleted_and_kept(fake_moodle, configured, monkeypatch, capsys):
    save_versions(fake_moodle, configured, 3)
    monkeypatch.setattr(database_manager.Cutie, 'select', lambda **_: 0)
    monkeypatch.setattr(database_manager.Cutie, 'select_multiple', lambda **_: [0])
    remove = os.remove

    def fail_for_open_file(path):
        if path.endswith('notes_old.pdf'):
            raise PermissionError('the file is in use')
        remove(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, 'remove', fail_for_open_file)
        database_manager.DatabaseManager(*configured).delete_old_files()

    output = capsys.readouterr().out
    assert 'Deleted 1 old files.' in output
    assert '1 files were kept' in output
