"""
The database and config.json name whole paths. If the folder of Moodle-DL was moved, renamed or copied, they still lead
to the old place. find_move() only looks, follow() corrects. Who follows a move holds the lock of the run.

The database does not say where the folder was. It shows in the paths themselves: the end of an old path leads to the
same file in the new folder, and what is left is the old folder.

A place in config.json that is missing can be a drive that is not connected. So the settings only count as old if the
database and files of it lie here in the same way as there.
"""

import contextlib
import itertools
import logging
import ntpath
import os
import posixpath
import re
import sqlite3
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any

from moodle_dl.config import ConfigHelper
from moodle_dl.path_identity import is_same_file, is_same_folder
from moodle_dl.utils import PathTools as PT

if TYPE_CHECKING:
    # session.py imports this module.
    from moodle_dl.core.session import Session

DATABASE_NAME = 'moodle_state.db'
_WINDOWS_PATH = re.compile(r'[A-Za-z]:[\\/]|\\\\')
# Each file lies at least in the folder of its course. A name alone could be any file.
_MIN_COMMON_PARTS = 2


class UnreadableDatabaseError(sqlite3.Error):
    "config.json names another folder, and only the database in this one could tell whether this one is a copy."

    def __init__(self, folder: Path, error: sqlite3.Error):
        super().__init__(
            f'The database in {folder} can not be read: {error}. Your settings also name another folder, and without'
            ' the database it is not clear which files belong to this one. Nothing was changed. If another program uses'
            ' this folder, close it and try again. If this folder is a copy, copy the first folder once more.'
        )
        self.folder = folder
        # The lower byte is the kind of the error. A locked database is not damaged.
        kind = (getattr(error, 'sqlite_errorcode', None) or 0) & 0xFF
        self.is_damaged = kind in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT)


class MoveKind(Enum):
    CLEAR = auto()
    # Files are here and in the old folder, for example after a copy.
    TWO_PLACES = auto()
    # Most files are not here.
    FEW_FILES = auto()


@dataclass(frozen=True)
class Move:
    kind: MoveKind
    old_folder: str
    new_folder: str
    # Of the current files with an old path
    found_files: int
    listed_files: int
    # False if only the files of runs with a relative path get their whole path
    is_another_place: bool
    has_old_settings: bool
    misc_files_path: Path
    download_path: Path
    # Only of files that are really here
    new_paths: Mapping[str, str] = field(repr=False)
    # For the other files of the old folders, whose names here are free
    paths_of_missing_files: Mapping[str, str] = field(repr=False)
    # Each old folder with its new one
    new_folders: Mapping[PurePath, Path]
    # misc_files_path and download_path of config.json
    saved_folders: tuple[Any, Any]

    @property
    def can_wait(self) -> bool:
        "Whether a run without an answer leaves everything else alone. With old settings it would use the old folder."
        return self.kind is MoveKind.FEW_FILES and not self.has_old_settings

    def is_file_here(self, path: str) -> bool:
        "Otherwise it can belong to the old folder."
        return self.relocate(path) == path and _is_inside(_read_path(path), self.download_path)

    def relocate(self, path: str) -> str:
        "Also for a path where no file is any more"
        whole_path = _read_path(path)
        for old_folder, new_folder in self.new_folders.items():
            if _was_in(whole_path, old_folder, new_folder):
                return str(new_folder.joinpath(*_parts_below(whole_path, old_folder)))
        return path


@dataclass(frozen=True)
class _SavedFile:
    saved_to: str
    path: PurePath
    is_current: bool


def find_move(session: 'Session') -> Move | None:
    """
    @return: None if there is nothing to correct
    @raise UnreadableSettingError: config.json does not say which folders to use
    @raise UnreadableDatabaseError: Nothing may use the folders of config.json
    @raise sqlite3.Error: The database can not be read, and the settings name no old folder
    """
    session.config.check_folders()
    return find_move_of(Path(session.opts.path), *_read_saved_folders(session.config))


def are_paths_settled(session: 'Session') -> bool:
    "Otherwise the paths, or even the database, can belong to another folder."
    move = find_move(session)
    return move is None or move.can_wait


def _read_saved_folders(config: ConfigHelper) -> tuple[Any, Any]:
    return config.get_property_or('misc_files_path'), config.get_property_or('download_path')


def find_move_of(folder: Path, misc_files_path: Any, download_path: Any, is_read_only: bool = False) -> Move | None:
    """
    @param misc_files_path: As in config.json, like `download_path`
    @param is_read_only: Does not even repair the database after a crash
    @raise sqlite3.Error: The database can not be read
    """
    folder = Path(os.path.abspath(folder))
    misc_folder, old_folder = _find_misc_files_folder(folder, misc_files_path, is_read_only)
    load_files = _load_saved_files if old_folder is None else _load_deciding_files
    files = load_files(misc_folder / DATABASE_NAME, is_read_only)
    downloads = Path(os.path.abspath(_find_download_folder(folder, download_path, old_folder)))

    # Of the files here that have an entry
    taken_paths: set[str] = set()
    files_elsewhere = []
    own_folders = (comparable_path(downloads), comparable_path(folder))
    other_folders = tuple(comparable_path(place) for place in _find_other_folders_in(downloads, folder))
    for file in files:
        path = comparable_path(file.path)
        # A file that is gone is not in place, because its folder can have been moved one level up.
        if path.startswith(own_folders) and not path.startswith(other_folders) and os.path.isfile(file.saved_to):
            taken_paths.add(path)
        else:
            files_elsewhere.append(file)

    new_folders: dict[PurePath, Path] = {}
    remaining = files_elsewhere
    if old_folder is not None:
        new_folders[old_folder] = folder
        remaining = [file for file in files_elsewhere if not _was_in(file.path, old_folder, folder)]
    for old_download_path in _find_old_folders(remaining, downloads, taken_paths):
        new_folders.setdefault(old_download_path, downloads)

    new_paths: dict[str, str] = {}
    missing_files: dict[str, Path] = {}
    listed, found = set(), set()
    is_in_two_places = False
    # Current files first, because an old version can have had the same path in another old folder.
    for file in sorted(files_elsewhere, key=lambda file: not file.is_current):
        if file.saved_to in new_paths or file.saved_to in missing_files:
            continue
        new_folder_of_file = next(
            ((old, new) for old, new in new_folders.items() if _was_in(file.path, old, new)), None
        )
        if new_folder_of_file is None:
            continue
        old, new = new_folder_of_file
        new_path = new.joinpath(*_parts_below(file.path, old))
        is_here = os.path.isfile(new_path) and comparable_path(new_path) not in taken_paths
        if is_here and os.path.isfile(file.saved_to):
            if is_same_file(file.saved_to, str(new_path)):
                # Another way to the same folder
                missing_files[file.saved_to] = new_path
                continue
            is_in_two_places = True
        if file.is_current:
            listed.add(file.saved_to)
        if is_here:
            new_paths[file.saved_to] = str(new_path)
            taken_paths.add(comparable_path(new_path))
            if file.is_current:
                found.add(file.saved_to)
        else:
            missing_files[file.saved_to] = new_path
            if os.path.isfile(file.saved_to) and os.path.isfile(_find_whole_folder(old, new, folder) / 'config.json'):
                # Somebody still works there, so this is a copy with only some of the files.
                is_in_two_places = True
    if not new_paths and old_folder is None:
        return None

    if is_in_two_places or not found and old_folder is not None:
        kind = MoveKind.TWO_PLACES
    elif 2 * len(found) < len(listed):
        kind = MoveKind.FEW_FILES
    else:
        kind = MoveKind.CLEAR
    old, new = next(iter(new_folders.items()))
    return Move(
        kind=kind,
        old_folder=str(_find_whole_folder(old, new, folder)),
        # The user knows the folder, not the one for the downloads in it.
        new_folder=str(folder if new.is_relative_to(folder) else new),
        found_files=len(found),
        listed_files=len(listed),
        is_another_place=old_folder is not None or any(_is_whole(path) for path in new_paths),
        has_old_settings=old_folder is not None,
        misc_files_path=misc_folder,
        download_path=downloads,
        new_paths=new_paths,
        paths_of_missing_files=_find_free_paths(missing_files, taken_paths),
        new_folders=new_folders,
        saved_folders=(misc_files_path, download_path),
    )


def _find_whole_folder(old: PurePath, new: Path, folder: Path) -> PurePath:
    "@return: The old folder of Moodle-DL, if `old` was only the one for the downloads in it"
    below = new.relative_to(folder).parts if new.is_relative_to(folder) else ()
    return old.parents[len(below) - 1] if below and old.parts[-len(below) :] == below else old


def follow(session: 'Session', move: Move) -> bool:
    """
    Changes only paths in config.json and in the database, and no other file. After a crash in between, find_move()
    finds the rest again.
    @param move: If it is not clear, the user has said that he wants the files here
    @return: False if nothing was changed, because somebody has chosen other folders since find_move()
    """
    config, folder = session.config, Path(os.path.abspath(session.opts.path))
    if move.has_old_settings:
        # First, because the settings tell where the database is.
        with config.in_one_write(may_replace_damaged_file=False):
            if _read_saved_folders(config) != move.saved_folders:
                return False
            has_download_path = config.get_property_or('download_path') is not None
            save_places(config, folder, str(move.misc_files_path), str(move.download_path) if has_download_path else '')
    # With the old path of a missing file, a later run would rename or replace files of the other folder.
    new_paths = {**move.paths_of_missing_files, **move.new_paths}
    session.open_database().correct_paths(new_paths, move.relocate)
    logging.debug('%d paths now lead to %r instead of %r', len(new_paths), move.new_folder, move.old_folder)
    return True


def save_places(config: ConfigHelper, folder: Path, misc_files_path: str, download_path: str) -> None:
    """
    Leaves settings that find_move() understands after the folder was moved or copied.
    @param folder: The one with config.json. A setting that leads there, or is empty, is not necessary.
    """
    if not misc_files_path or is_same_folder(Path(misc_files_path), folder):
        # If the downloads are in a folder in here, only a whole path of the database tells where the old folder was.
        parents = Path(download_path).parents if os.path.isabs(download_path) else ()
        misc_files_path = next((str(parent) for parent in parents if is_same_folder(parent, folder)), '')
    if download_path and is_same_folder(Path(download_path), folder):
        download_path = ''
    for key, path in (('misc_files_path', misc_files_path), ('download_path', download_path)):
        if path:
            config.set_property(key, path)
        else:
            config.remove_property(key)


def find_misc_files_folder(session: 'Session') -> Path:
    "Where the database and the lock of the run are, also as long as config.json names the old place"
    setting = session.config.get_property_or('misc_files_path')
    try:
        return _find_misc_files_folder(Path(session.opts.path), setting)[0]
    except UnreadableDatabaseError as error:
        return error.folder


def comparable_path(path: str | PurePath) -> str:
    "With a separator at the end, so that only whole parts of a path are compared"
    path = str(path).removeprefix(PT.LONG_PATH_PREFIX)
    # macOS can spell an umlaut in two ways.
    return os.path.join(os.path.normcase(os.path.normpath(unicodedata.normalize('NFC', path))), '')


def read_only_address(database: Path) -> str:
    "Opened like this, SQLite neither creates nor changes a file."
    return f'{_address_of(database)}?mode=ro'


def _address_of(database: PurePath) -> str:
    address = database.as_uri()
    # The server of a network path of Windows. SQLite wants it in the path.
    return address if address.startswith('file:///') else address.replace('file://', 'file:////', 1)


def _place_of_setting(folder: Path, setting: Any) -> Path:
    return Path(setting) if isinstance(setting, str) and setting else folder


def _find_misc_files_folder(folder: Path, setting: Any, is_read_only: bool = False) -> tuple[Path, PurePath | None]:
    "@return: The folder of the database, and the old folder of Moodle-DL if the setting still leads there"
    place = _place_of_setting(folder, setting)
    if not isinstance(setting, str) or not _is_whole(setting):
        return place, None
    folder = Path(os.path.abspath(folder))
    old_place = _read_path(setting)
    has_database = os.path.isfile(place / DATABASE_NAME)
    for old_folder in reversed((old_place, *old_place.parents)):
        new_place = folder.joinpath(*_parts_below(old_place, old_folder))
        if not os.path.isfile(new_place / DATABASE_NAME):
            continue
        is_first_folder_there = os.path.isfile(old_folder / 'config.json')
        if has_database and (
            is_same_file(str(place / DATABASE_NAME), str(new_place / DATABASE_NAME))
            # Only the first folder of a copy has it. Otherwise the user keeps nothing but the database there.
            or not is_first_folder_there
        ):
            continue
        try:
            files = _load_deciding_files(new_place / DATABASE_NAME, is_read_only)
        except UnreadableDatabaseError as error:
            if error.is_damaged and not is_first_folder_there and os.path.isdir(place):
                # The user has chosen a new place because of the damage.
                continue
            raise
        if is_first_folder_there and os.path.getsize(new_place / DATABASE_NAME) == 0:
            # SQLite takes it for a database without files.
            raise UnreadableDatabaseError(new_place, sqlite3.DatabaseError('the file is empty'))
        if _belongs_to_moved_folder(files, old_folder, folder):
            return new_place, old_folder
    return place, None


def _belongs_to_moved_folder(files: list[_SavedFile], old_folder: PurePath, folder: Path) -> bool:
    "Otherwise the database is left over from before the user has chosen another place for it."
    if any(
        _is_inside(file.path, folder) and not file.path.is_relative_to(old_folder) and os.path.isfile(file.saved_to)
        for file in files
    ):
        return False
    return any(
        file.is_current
        and _was_in(file.path, old_folder, folder)
        and os.path.isfile(folder.joinpath(*_parts_below(file.path, old_folder)))
        for file in files
    )


def _find_download_folder(folder: Path, setting: Any, old_folder: PurePath | None) -> Path:
    place = _place_of_setting(folder, setting)
    if old_folder is None or not isinstance(setting, str) or not _is_whole(setting):
        return place
    old_place = _read_path(setting)
    if not old_place.is_relative_to(old_folder):
        return place
    new_place = folder.joinpath(*_parts_below(old_place, old_folder))
    return new_place if os.path.isdir(new_place) or not os.path.isdir(place) else place


def _find_old_folders(files: Iterable[_SavedFile], downloads: Path, taken_paths: Iterable[str]) -> list[PurePath]:
    "@return: Those with the most files here first"
    names = _names_in(downloads)
    votes = Counter()
    for file in files:
        for old_folder in file.path.parents[_MIN_COMMON_PARTS - 1 :]:
            below = _parts_below(file.path, old_folder)
            if (
                _comparable_name(below[0]) in names
                and _was_in(file.path, old_folder, downloads)
                and os.path.isfile(downloads.joinpath(*below))
            ):
                votes[old_folder] += 1
    return [
        folder
        for folder in sorted(votes, key=lambda folder: (-votes[folder], len(folder.parts)))
        # A folder in here that still has files was not moved up. Only some of its files are missing.
        if not (_is_inside(folder, downloads) and any(path.startswith(comparable_path(folder)) for path in taken_paths))
    ]


def _find_free_paths(paths: Mapping[str, Path], taken_paths: Iterable[str]) -> dict[str, str]:
    "No two entries get the same path, otherwise a new version of one file would replace the other."
    taken_paths = set(taken_paths)
    free_paths = {}
    for old_path, path in paths.items():
        free_path = path
        for number in itertools.count(1):
            if comparable_path(free_path) not in taken_paths and (free_path == path or not os.path.lexists(free_path)):
                break
            free_path = path.with_name(f'{path.stem}_{number:02d}{path.suffix}')
        taken_paths.add(comparable_path(free_path))
        free_paths[old_path] = str(free_path)
    return free_paths


def _load_deciding_files(database: Path, is_read_only: bool) -> list[_SavedFile]:
    try:
        return _load_saved_files(database, is_read_only)
    except sqlite3.Error as error:
        raise UnreadableDatabaseError(database.parent, error) from error


def _load_saved_files(database: Path, is_read_only: bool) -> list[_SavedFile]:
    if not os.path.isfile(database):
        return []
    address = _address_of(Path(os.path.abspath(database)))
    mode = 'ro' if is_read_only else 'rw'
    with contextlib.closing(sqlite3.connect(f'{address}?mode={mode}', uri=True, timeout=5)) as connection:
        # A database of an older version does not have all of them.
        columns = {row[1] for row in connection.execute('PRAGMA table_info(files)')}
        if 'saved_to' not in columns:
            return []
        is_current = ' AND '.join(f'{name} = 0' for name in ('deleted', 'modified', 'moved') if name in columns)
        rows = connection.execute(f"SELECT saved_to, {is_current or 1} FROM files WHERE saved_to != ''")
        return [
            _SavedFile(saved_to, _read_path(saved_to), bool(is_current))
            for saved_to, is_current in rows
            if isinstance(saved_to, str)
        ]


def _is_whole(path: str) -> bool:
    "Also for a path of another system, because a drive can be used with both"
    path = path.removeprefix(PT.LONG_PATH_PREFIX)
    return path.startswith('/') or _WINDOWS_PATH.match(path) is not None


def _read_path(path: str) -> PurePath:
    path = path.removeprefix(PT.LONG_PATH_PREFIX)
    if _WINDOWS_PATH.match(path):
        return PureWindowsPath(ntpath.normpath(path))
    if path.startswith('/'):
        return PurePosixPath(posixpath.normpath(path))
    return PurePath(os.path.abspath(path))


def _parts_below(path: PurePath, folder: PurePath) -> tuple[str, ...]:
    return path.parts[len(folder.parts) :]


def _is_inside(path: PurePath, folder: Path) -> bool:
    return comparable_path(path).startswith(comparable_path(folder))


def _was_in(path: PurePath, old_folder: PurePath, new_folder: Path) -> bool:
    "The new folder can lie in the old one. Then what is in the new one is already right."
    if not path.is_relative_to(old_folder) or comparable_path(old_folder) == comparable_path(new_folder):
        return False
    return _is_inside(old_folder, new_folder) or not _is_inside(path, new_folder)


def _find_other_folders_in(downloads: Path, folder: Path) -> list[Path]:
    "Folders of Moodle-DL with a login and files of their own, for example the first one if this is a copy around it"
    try:
        places = [downloads / name for name in os.listdir(downloads)]
    except OSError:
        return []
    return [
        place
        for place in places
        if os.path.isfile(place / 'config.json')
        and os.path.isfile(place / DATABASE_NAME)
        and comparable_path(place) != comparable_path(folder)
    ]


def _names_in(folder: Path) -> set[str]:
    try:
        return {_comparable_name(name) for name in os.listdir(folder)}
    except OSError:
        return set()


def _comparable_name(name: str) -> str:
    return unicodedata.normalize('NFC', name).casefold()
