"""
Which folder Moodle-DL works in, if the user chooses it in the window. The answer is what will happen with the folder,
before anything on the disk changes. Moodle-DL never spreads its files between other files.
"""

import contextlib
import errno
import itertools
import json
import os
import re
import sqlite3
import uuid
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import Any

from moodle_dl.core.moved_folder import (
    DATABASE_NAME,
    Move,
    MoveKind,
    comparable_path,
    find_move_of,
    read_only_address,
)
from moodle_dl.packaged_program import folder_of_program

FOLDER_NAME = 'Moodle-DL'

_MADE_BY_THE_SYSTEM = {'.ds_store', 'desktop.ini', 'thumbs.db', 'lost+found', 'system volume information'}
_CLOUD_FOLDERS = {
    'OneDrive': r'onedrive\b',
    'Dropbox': r'dropbox\b',
    'Google Drive': r'google ?drive\b',
    'Nextcloud': r'nextcloud\b',
    'ownCloud': r'owncloud\b',
}
_NO_SPACE = (errno.ENOSPC, getattr(errno, 'EDQUOT', errno.ENOSPC))
_NOT_ALLOWED = (errno.EACCES, errno.EPERM, errno.EROFS)


class FolderKind(Enum):
    NEW = auto()
    EMPTY = auto()
    # Moodle-DL has already worked there.
    IN_USE = auto()
    # The user chose a folder with files that Moodle-DL has saved, for example a course.
    IN_USE_AROUND_THE_CHOSEN = auto()
    # A new folder, because the chosen one has other files.
    NEW_INSIDE_THE_CHOSEN = auto()


@dataclass(frozen=True)
class FolderChoice:
    # Where Moodle-DL will work. This can be another folder than the chosen one.
    path: Path
    kind: FolderKind
    name_of_the_chosen: str
    # Where the files of Moodle-DL were before they were moved to `path`
    old_place: str | None = None

    @property
    def is_in_use(self) -> bool:
        return self.kind in (FolderKind.IN_USE, FolderKind.IN_USE_AROUND_THE_CHOSEN)


class FolderState(Enum):
    USABLE = auto()
    GONE = auto()
    WRITE_PROTECTED = auto()


class FolderOfTheProgramError(ValueError):
    "An update or the removal of the program would delete the folder."


def choose_folder(chosen: Path, shared_folders: Collection[Path] = ()) -> FolderChoice:
    "@param shared_folders: Like Documents. They count as full of other files, also if they are empty."
    if not chosen.is_absolute():
        raise ValueError(f'chosen must be a whole path, not {chosen}')
    name = chosen.name or str(chosen)
    if is_in_use(chosen):
        return FolderChoice(chosen, FolderKind.IN_USE, name, _find_old_place(chosen))
    if not os.path.lexists(chosen):
        return FolderChoice(chosen, FolderKind.NEW, name)
    for parent in chosen.parents:
        if is_in_use(parent) and _has_saved_files_in(parent, chosen):
            return FolderChoice(parent, FolderKind.IN_USE_AROUND_THE_CHOSEN, name)
    is_shared = os.path.ismount(chosen) or any(is_same_folder(chosen, folder) for folder in shared_folders)
    if not is_shared and _is_empty(chosen):
        return FolderChoice(chosen, FolderKind.EMPTY, name)
    return _own_folder_in(chosen, FolderKind.NEW_INSIDE_THE_CHOSEN)


def propose_folder(home: Path) -> FolderChoice:
    "For the first start"
    return _own_folder_in(home, FolderKind.NEW)


def _own_folder_in(parent: Path, kind_of_a_new_one: FolderKind) -> FolderChoice:
    name = parent.name or str(parent)
    for folder in _possible_folders_in(parent):
        if is_in_use(folder):
            return FolderChoice(folder, FolderKind.IN_USE, name)
        if not os.path.lexists(folder):
            return FolderChoice(folder, kind_of_a_new_one, name)
        if _is_empty(folder):
            return FolderChoice(folder, FolderKind.EMPTY, name)
    raise AssertionError('There is always a next number')


def _possible_folders_in(parent: Path) -> Iterator[Path]:
    yield parent / FOLDER_NAME
    for number in itertools.count(2):
        yield parent / f'{FOLDER_NAME} {number}'


def is_in_use(folder: Path) -> bool:
    "Whether Moodle-DL has already worked there"
    if os.path.isfile(folder / DATABASE_NAME):
        return True
    # Many programs have a file with this name.
    return not _read_config(folder).keys().isdisjoint({'moodle_domain', 'token'})


def _read_config(folder: Path) -> dict[str, Any]:
    "Empty if there is none, or if it is not one of Moodle-DL"
    try:
        config = json.loads((folder / 'config.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        return {}
    return config if isinstance(config, dict) else {}


def _has_saved_files_in(archive: Path, folder: Path) -> bool:
    "@return: False if the database can not be read"
    move = _find_move(archive)
    if move is None:
        misc_files_path = _read_config(archive).get('misc_files_path')
        database = archive / (misc_files_path if isinstance(misc_files_path, str) else '') / DATABASE_NAME
    else:
        database = archive / move.misc_files_path / DATABASE_NAME
    # A run that was started with a relative path has saved such paths.
    beginnings = {comparable_path(folder.relative_to(base)) for base in (archive, *archive.parents)}
    beginnings.add(comparable_path(folder))
    if move is not None:
        beginnings.update(
            comparable_path(old_folder / folder.relative_to(new_folder))
            for old_folder, new_folder in move.new_folders.items()
            if folder.is_relative_to(new_folder)
        )
    try:
        with contextlib.closing(sqlite3.connect(read_only_address(database), uri=True, timeout=1)) as connection:
            saved_paths = connection.execute("SELECT saved_to FROM files WHERE saved_to != ''")
            return any(comparable_path(str(path)).startswith(tuple(beginnings)) for (path,) in saved_paths)
    except (sqlite3.Error, ValueError):
        return False


def _find_move(archive: Path) -> Move | None:
    "@return: None also if the database can not be read"
    config = _read_config(archive)
    try:
        return find_move_of(archive, config.get('misc_files_path'), config.get('download_path'), is_read_only=True)
    except (sqlite3.Error, ValueError):
        return None


def _find_old_place(archive: Path) -> str | None:
    "@return: None also if it is not clear, because then the program asks"
    move = _find_move(archive)
    is_clear = move is not None and move.kind is MoveKind.CLEAR and move.is_another_place
    return move.old_folder if is_clear else None


def _is_empty(folder: Path) -> bool:
    try:
        return all(name.lower() in _MADE_BY_THE_SYSTEM for name in os.listdir(folder))
    except OSError:
        return False


def is_same_folder(folder: Path, other: Path) -> bool:
    return normal_path(folder) == normal_path(other)


def normal_path(folder: Path) -> str:
    "The same for each spelling of a folder, also if it does not exist"
    return os.path.normcase(os.path.realpath(folder))


def find_cloud(folder: Path) -> str | None:
    "@return: The name of the cloud that seems to sync the folder, empty if the name is not known, None without a cloud"
    for variable, value in os.environ.items():
        # OneDrive for a company has a variable of its own.
        if variable.lower().startswith('onedrive') and os.path.isabs(value) and _is_inside(folder, Path(value)):
            return 'OneDrive'
    parts = [part.lower() for part in folder.parts]
    for name, pattern in _CLOUD_FOLDERS.items():
        if any(re.match(pattern, part) for part in parts):
            return name
    # Where macOS keeps the folders of all clouds
    places = list(itertools.pairwise(parts))
    if ('library', 'mobile documents') in places:
        return 'iCloud'
    return '' if ('library', 'cloudstorage') in places else None


def _is_inside(folder: Path, other: Path) -> bool:
    return Path(normal_path(folder)).is_relative_to(normal_path(other))


def prepare_folder(folder: Path) -> None:
    """
    Creates the folder if it is not there, and tries whether files can be saved in it.
    @raise FolderOfTheProgramError: The folder belongs to the program
    @raise OSError: Nothing can be saved there. is_disk_full() tells one reason apart.
    """
    program = folder_of_program()
    if program is not None and _is_inside(folder, Path(program)):
        raise FolderOfTheProgramError(f'{folder} belongs to the program')
    folder.mkdir(parents=True, exist_ok=True)
    _try_to_write(folder)


def is_disk_full(error: OSError) -> bool:
    return error.errno in _NO_SPACE


def look_at_last_folder(folder: Path, was_in_use: bool) -> FolderState:
    "@param was_in_use: Without a login the last time, it is normal that the folder is still empty."
    if not os.path.isdir(folder):
        return FolderState.GONE
    can_look_inside = os.access(folder, os.R_OK | os.X_OK)
    # An empty folder is what Linux shows in place of a drive that is not connected. A damaged config.json is reported
    # when it is read.
    is_nothing_there = not is_in_use(folder) and not os.path.isfile(folder / 'config.json')
    if was_in_use and can_look_inside and is_nothing_there:
        return FolderState.GONE
    try:
        _try_to_write(folder)
    except OSError as error:
        if error.errno in _NOT_ALLOWED:
            return FolderState.WRITE_PROTECTED
    return FolderState.USABLE


def _try_to_write(folder: Path) -> None:
    # Not os.access(), which does not know the rights of Windows. Not tempfile, which tries again for minutes there.
    path = folder / f'.moodle-dl-{uuid.uuid4().hex}'
    try:
        with open(path, 'xb') as file:
            file.write(b'Moodle-DL')
    finally:
        with contextlib.suppress(OSError):
            path.unlink()
