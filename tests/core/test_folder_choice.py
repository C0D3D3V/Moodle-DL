"""What happens with the folder that the user chooses in the window."""

import errno
import json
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


@pytest.mark.parametrize('file_in_use', ['config.json', 'moodle_state.db'])
def test_course_folder_leads_to_the_folder_around_it(tmp_path, file_in_use):
    archive = use_with_moodle_dl(tmp_path / 'Moodle')
    if file_in_use == 'moodle_state.db':
        (archive / 'config.json').rename(archive / file_in_use)
    course = fill(archive / 'Algebra' / 'Week 1')

    choice = choose_folder(course)

    assert (choice.path, choice.kind) == (archive, FolderKind.IN_USE_AROUND_THE_CHOSEN)
    assert choice.name_of_the_chosen == 'Week 1'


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


@pytest.mark.parametrize(
    ('error', 'state'), [(errno.EROFS, FolderState.WRITE_PROTECTED), (errno.ENOSPC, FolderState.USABLE)]
)
def test_only_missing_rights_make_the_last_folder_write_protected(tmp_path, monkeypatch, error, state):
    def fail(*_args, **_kwargs):
        raise OSError(error, 'Refused')

    use_with_moodle_dl(tmp_path)
    monkeypatch.setattr(folder_choice, 'open', fail, raising=False)

    assert look_at_last_folder(tmp_path, was_in_use=True) is state
