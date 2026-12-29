"""What happens with the folder that the user chooses in the window."""

import contextlib
import errno
import json
import os
import sqlite3
from pathlib import Path

import pytest

from moodle_dl.core import folder_choice
from moodle_dl.core.folder_choice import (
    FolderKind,
    FolderOfTheProgramError,
    FolderState,
    choose_folder,
    find_cloud,
    is_disk_full,
    look_at_last_folder,
    prepare_folder,
    propose_folder,
)


def use_with_moodle_dl(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'config.json').write_text(json.dumps({'moodle_domain': 'moodle.example'}), encoding='utf-8')
    return folder


def fill(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'thesis.txt').write_text('mine', encoding='utf-8')
    return folder


def files_in(folder: Path) -> list[Path]:
    return sorted(folder.rglob('*'))


def test_new_folder_is_proposed_in_the_home_folder_and_not_created(tmp_path):
    choice = propose_folder(tmp_path)

    assert (choice.path, choice.kind) == (tmp_path / 'Moodle-DL', FolderKind.NEW)
    assert files_in(tmp_path) == []


def test_proposal_goes_on_with_a_folder_in_use(tmp_path):
    use_with_moodle_dl(tmp_path / 'Moodle-DL')

    assert propose_folder(tmp_path).kind is FolderKind.IN_USE


def test_proposal_leaves_a_folder_with_other_files_alone(tmp_path):
    fill(tmp_path / 'Moodle-DL')
    (tmp_path / 'Moodle-DL 2').write_text('a file, not a folder', encoding='utf-8')

    assert propose_folder(tmp_path).path == tmp_path / 'Moodle-DL 3'


def test_empty_folder_is_taken_as_it_is(tmp_path):
    for name in ('.DS_Store', 'desktop.ini', 'Thumbs.db'):
        (tmp_path / name).touch()
    (tmp_path / 'lost+found').mkdir()

    choice = choose_folder(tmp_path)

    assert (choice.path, choice.kind) == (tmp_path, FolderKind.EMPTY)


def test_between_other_files_a_folder_of_its_own_is_used(tmp_path):
    choice = choose_folder(fill(tmp_path / 'Uni'))

    assert (choice.path, choice.kind) == (tmp_path / 'Uni' / 'Moodle-DL', FolderKind.NEW_INSIDE_THE_CHOSEN)
    assert choice.name_of_the_chosen == 'Uni'


def test_folder_in_use_between_other_files_goes_on(tmp_path):
    use_with_moodle_dl(fill(tmp_path / 'Uni') / 'Moodle-DL')

    choice = choose_folder(tmp_path / 'Uni')

    assert (choice.path, choice.kind) == (tmp_path / 'Uni' / 'Moodle-DL', FolderKind.IN_USE)


def test_empty_documents_folder_counts_as_full(tmp_path):
    choice = choose_folder(tmp_path, shared_folders=[tmp_path])

    assert choice.path == tmp_path / 'Moodle-DL'


def test_root_of_a_drive_counts_as_full(tmp_path):
    root = Path(tmp_path.anchor)

    choice = choose_folder(root)

    assert choice.path.parent == root
    assert choice.name_of_the_chosen == str(root)


def save_file(archive: Path, saved_to: Path | str, database: Path | None = None) -> None:
    "Only the part of the table that the choice reads"
    with contextlib.closing(sqlite3.connect((database or archive) / 'moodle_state.db')) as connection:
        connection.execute('CREATE TABLE IF NOT EXISTS files (saved_to text)')
        connection.execute('INSERT INTO files VALUES (?)', (str(saved_to),))
        connection.commit()


def test_course_folder_leads_to_the_folder_around_it(tmp_path):
    archive = use_with_moodle_dl(tmp_path / 'Moodle')
    week = fill(archive / 'Algebra' / 'Week 1')
    save_file(archive, week / 'Sheets' / 'sheet.pdf')
    files_before = files_in(archive)

    for chosen in (week, week.parent):
        choice = choose_folder(chosen)

        assert (choice.path, choice.kind) == (archive, FolderKind.IN_USE_AROUND_THE_CHOSEN)
        assert choice.name_of_the_chosen == chosen.name
    assert files_in(archive) == files_before


@pytest.mark.parametrize('saved_to', ['./Algebra/sheet.pdf', 'Moodle/Algebra/sheet.pdf'])
def test_files_of_a_run_with_a_relative_path_count_too(tmp_path, saved_to):
    archive = use_with_moodle_dl(tmp_path / 'Moodle')
    save_file(archive, saved_to)

    assert choose_folder(fill(archive / 'Algebra')).path == archive


def test_database_in_another_folder_is_found(tmp_path):
    archive = use_with_moodle_dl(tmp_path / 'Moodle')
    (tmp_path / 'state').mkdir()
    (archive / 'config.json').write_text(
        json.dumps({'token': 'x', 'misc_files_path': str(tmp_path / 'state')}), encoding='utf-8'
    )
    save_file(archive, archive / 'Algebra' / 'sheet.pdf', tmp_path / 'state')

    assert choose_folder(fill(archive / 'Algebra')).path == archive


def test_other_folder_inside_of_an_archive_counts_as_any_other(tmp_path):
    home = use_with_moodle_dl(tmp_path)
    save_file(home, home / 'Course 2' / 'sheet.pdf')
    (home / 'Second account').mkdir()
    fill(home / 'Course')

    empty, full = choose_folder(home / 'Second account'), choose_folder(home / 'Course')

    assert (empty.path, empty.kind) == (home / 'Second account', FolderKind.EMPTY)
    assert (full.path, full.kind) == (home / 'Course' / 'Moodle-DL', FolderKind.NEW_INSIDE_THE_CHOSEN)


@pytest.mark.parametrize('database', [None, b'', b'no database at all'])
def test_database_that_can_not_be_read_is_left_alone(tmp_path, database):
    archive = use_with_moodle_dl(tmp_path / 'Moodle')
    (archive / 'New').mkdir()
    if database is not None:
        (archive / 'moodle_state.db').write_bytes(database)
    files_before = files_in(archive)

    assert choose_folder(archive / 'New').kind is FolderKind.EMPTY
    assert files_in(archive) == files_before
    if database is not None:
        assert (archive / 'moodle_state.db').read_bytes() == database


@pytest.mark.parametrize('content', ['{"compilerOptions": {}}', '["token"]', '{broken', '\udcff', '[' * 100_000])
def test_config_of_another_program_is_another_file(tmp_path, content):
    (tmp_path / 'config.json').write_text(content, encoding='utf-8', errors='surrogateescape')

    assert choose_folder(tmp_path).kind is FolderKind.NEW_INSIDE_THE_CHOSEN


def test_part_of_a_path_is_refused():
    with pytest.raises(ValueError, match='chosen'):
        choose_folder(Path('Moodle-DL'))


@pytest.mark.parametrize(
    ('path', 'cloud'),
    [
        ('Users/Robin/OneDrive - Uni Nordhaven/Moodle-DL', 'OneDrive'),
        ('home/robin/Nextcloud/Moodle-DL', 'Nextcloud'),
        ('Users/robin/Library/CloudStorage/GoogleDrive-robin/Moodle-DL', 'Google Drive'),
        ('Users/robin/Library/CloudStorage/Box-Box/Moodle-DL', ''),
        ('Users/robin/Library/Mobile Documents/com~apple~CloudDocs', 'iCloud'),
        ('home/robin/Dropboxes/Moodle-DL', None),
        ('home/robin/Moodle-DL', None),
    ],
)
def test_folder_of_a_cloud_is_recognised(path, cloud, monkeypatch):
    monkeypatch.delenv('OneDrive', raising=False)

    assert find_cloud(Path('/') / path) == cloud


def test_onedrive_with_another_name_is_recognised_by_its_variable(tmp_path, monkeypatch):
    monkeypatch.setenv('OneDriveCommercial', str(tmp_path))

    assert find_cloud(tmp_path / 'Moodle-DL') == 'OneDrive'


def test_prepared_folder_exists_and_is_empty(tmp_path):
    prepare_folder(tmp_path / 'Uni' / 'Moodle-DL')

    assert files_in(tmp_path) == [tmp_path / 'Uni', tmp_path / 'Uni' / 'Moodle-DL']


def test_file_in_place_of_the_folder_is_refused(tmp_path):
    (tmp_path / 'Moodle-DL').touch()

    with pytest.raises(OSError):
        prepare_folder(tmp_path / 'Moodle-DL')


def test_full_disk_is_told_apart(tmp_path, monkeypatch):
    def fail(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, 'No space left on device')

    monkeypatch.setattr(folder_choice, 'open', fail, raising=False)

    with pytest.raises(OSError) as raised:
        prepare_folder(tmp_path)

    assert is_disk_full(raised.value)
    assert not is_disk_full(PermissionError(errno.EACCES, 'Permission denied'))


def test_folder_of_the_program_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(folder_choice, 'folder_of_program', lambda: str(tmp_path / 'program'))

    with pytest.raises(FolderOfTheProgramError):
        prepare_folder(tmp_path / 'program' / 'files')

    assert not (tmp_path / 'program').exists()


def test_last_folder_in_use_is_usable_and_unchanged(tmp_path):
    use_with_moodle_dl(tmp_path)

    assert look_at_last_folder(tmp_path, was_in_use=True) is FolderState.USABLE
    assert files_in(tmp_path) == [tmp_path / 'config.json']


def test_missing_last_folder_is_never_created(tmp_path):
    assert look_at_last_folder(tmp_path / 'gone', was_in_use=False) is FolderState.GONE
    assert files_in(tmp_path) == []


def test_empty_last_folder_looks_like_a_drive_that_is_not_connected(tmp_path):
    assert look_at_last_folder(tmp_path, was_in_use=True) is FolderState.GONE
    assert look_at_last_folder(tmp_path, was_in_use=False) is FolderState.USABLE


def test_last_folder_with_damaged_settings_is_there(tmp_path):
    (tmp_path / 'config.json').write_text('{broken', encoding='utf-8')

    assert look_at_last_folder(tmp_path, was_in_use=True) is FolderState.USABLE


@pytest.mark.skipif(not hasattr(os, 'geteuid') or os.geteuid() == 0, reason='Needs rights that count for this user')
def test_folder_without_any_rights_is_not_called_missing(tmp_path):
    use_with_moodle_dl(tmp_path / 'Moodle-DL')
    (tmp_path / 'Moodle-DL').chmod(0)
    try:
        state = look_at_last_folder(tmp_path / 'Moodle-DL', was_in_use=True)
    finally:
        (tmp_path / 'Moodle-DL').chmod(0o700)

    assert state is FolderState.WRITE_PROTECTED


@pytest.mark.parametrize(
    ('error', 'state'), [(errno.EROFS, FolderState.WRITE_PROTECTED), (errno.ENOSPC, FolderState.USABLE)]
)
def test_only_missing_rights_make_the_last_folder_write_protected(tmp_path, monkeypatch, error, state):
    def fail(*_args, **_kwargs):
        raise OSError(error, 'Refused')

    use_with_moodle_dl(tmp_path)
    monkeypatch.setattr(folder_choice, 'open', fail, raising=False)

    assert look_at_last_folder(tmp_path, was_in_use=True) is state
