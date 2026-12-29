"""
The database and config.json name whole paths. If the folder of Moodle-DL was moved, renamed or copied, they still lead
to the old place. find_move() only looks, follow() corrects. Who follows a move holds the lock of the run.

The database does not say where the folder was. It shows in the paths themselves: the end of an old path leads to the
same file in the new folder, and what is left is the old folder.
"""

import contextlib
import logging
import ntpath
import os
import posixpath
import re
import sqlite3
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any

from moodle_dl.core.session import Session
from moodle_dl.path_identity import find_file_id
from moodle_dl.utils import PathTools as PT

DATABASE_NAME = 'moodle_state.db'
_WINDOWS_PATH = re.compile(r'[A-Za-z]:[\\/]|\\\\')
# Each file lies at least in the folder of its course. A name alone could be any file.
_MIN_COMMON_PARTS = 2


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
    new_paths: dict[str, str] = field(repr=False)
    # Each old folder of downloads
    old_download_paths: tuple[PurePath, ...]

    @property
    def can_wait(self) -> bool:
        "Whether a run without an answer leaves everything else alone. With old settings it would use the old folder."
        return self.kind is MoveKind.FEW_FILES and not self.has_old_settings

    def relocate(self, path: str) -> str:
        "Also for a path where no file is any more"
        whole_path = _read_path(path)
        if _is_in_place(whole_path, self.download_path, _names_in(self.download_path)):
            return path
        for old_download_path in self.old_download_paths:
            if whole_path.is_relative_to(old_download_path):
                return str(self.download_path.joinpath(*_parts_below(whole_path, old_download_path)))
        return path


@dataclass(frozen=True)
class _SavedFile:
    saved_to: str
    path: PurePath
    is_current: bool


def find_move(session: Session) -> Move | None:
    """
    @return: None if there is nothing to correct
    @raise sqlite3.Error: The database can not be read
    """
    config = session.config
    return find_move_of(
        Path(session.opts.path),
        config.get_property_or('misc_files_path'),
        config.get_property_or('download_path'),
    )


def find_move_of(folder: Path, misc_files_path: Any, download_path: Any, is_read_only: bool = False) -> Move | None:
    """
    @param misc_files_path: As in config.json, like `download_path`
    @param is_read_only: Does not even repair the database after a crash
    @raise sqlite3.Error: The database can not be read
    """
    folder = Path(os.path.abspath(folder))
    misc_folder, old_folder = _find_misc_files_folder(folder, misc_files_path, is_read_only)
    files = _load_saved_files(misc_folder / DATABASE_NAME, is_read_only)
    downloads = _find_download_folder(folder, download_path, old_folder, files)
    has_old_settings = old_folder is not None or downloads != _place_of_setting(folder, download_path)
    downloads = Path(os.path.abspath(downloads))

    names = _names_in(downloads)
    claimed_paths = set()
    files_elsewhere = []
    for file in files:
        if _is_in_place(file.path, downloads, names):
            claimed_paths.add(comparable_path(file.path))
        else:
            files_elsewhere.append(file)

    new_paths: dict[str, str] = {}
    listed, found = set(), set()
    is_in_two_places = False
    old_download_paths = _find_old_folders(files_elsewhere, downloads, names)
    if not old_download_paths and old_folder is not None:
        old_download_paths = {old_folder: [file for file in files_elsewhere if file.path.is_relative_to(old_folder)]}
    for old_download_path, files_there in old_download_paths.items():
        for file in files_there:
            new_path = str(downloads.joinpath(*_parts_below(file.path, old_download_path)))
            is_here = os.path.isfile(new_path) and comparable_path(new_path) not in claimed_paths
            is_there = os.path.isfile(file.saved_to)
            if is_here and is_there:
                if find_file_id(file.saved_to) == find_file_id(new_path):
                    # Another way to the same folder, or nobody can know.
                    continue
                is_in_two_places = True
            if file.is_current:
                listed.add(file.saved_to)
            if is_here:
                new_paths[file.saved_to] = new_path
                if file.is_current:
                    found.add(file.saved_to)
    if not new_paths and not has_old_settings:
        return None

    if is_in_two_places:
        kind = MoveKind.TWO_PLACES
    elif 2 * len(found) < len(listed):
        kind = MoveKind.FEW_FILES
    else:
        kind = MoveKind.CLEAR
    old, new = next(iter(old_download_paths), old_folder or folder), downloads
    if downloads.is_relative_to(folder):
        # The user knows the folder, not the one for the downloads in it.
        below = downloads.relative_to(folder).parts
        new = folder
        if below and old.parts[-len(below) :] == below:
            old = old.parents[len(below) - 1]
    return Move(
        kind=kind,
        old_folder=str(old),
        new_folder=str(new),
        found_files=len(found),
        listed_files=len(listed),
        is_another_place=has_old_settings or any(_is_whole(path) for path in new_paths),
        has_old_settings=has_old_settings,
        misc_files_path=misc_folder,
        download_path=downloads,
        new_paths=new_paths,
        old_download_paths=tuple(old_download_paths),
    )


def follow(session: Session, move: Move) -> None:
    """
    Changes only paths in config.json and in the database, and no other file. After a crash in between, find_move()
    finds the rest again.
    """
    config, folder = session.config, Path(os.path.abspath(session.opts.path))
    if move.has_old_settings:
        # First, because the settings tell where the database is.
        with config.in_one_write():
            for key, place in (('misc_files_path', move.misc_files_path), ('download_path', move.download_path)):
                if config.get_property_or(key) is None:
                    continue
                if comparable_path(place) == comparable_path(folder):
                    config.remove_property(key)
                else:
                    config.set_property(key, str(place))
    session.open_database().correct_paths(move.new_paths, move.relocate)
    logging.debug('%d paths now lead to %r instead of %r', len(move.new_paths), move.new_folder, move.old_folder)


def find_misc_files_folder(session: Session) -> Path:
    "Where the database and the lock of the run are, also as long as config.json names the old place"
    setting = session.config.get_property_or('misc_files_path')
    try:
        return _find_misc_files_folder(Path(session.opts.path), setting)[0]
    except sqlite3.Error:
        return _place_of_setting(Path(session.opts.path), setting)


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
    if _is_inside(place, folder) and os.path.isdir(place):
        return place, None
    old_place = _read_path(setting)
    for old_folder in reversed((old_place, *old_place.parents)):
        new_place = folder.joinpath(*_parts_below(old_place, old_folder))
        if not os.path.isfile(new_place / DATABASE_NAME):
            continue
        files = _load_saved_files(new_place / DATABASE_NAME, is_read_only)
        names = _names_in(folder)
        # Then the user has chosen another place for the database, and this is the one from before.
        is_left_over = any(_is_in_place(file.path, folder, names) for file in files)
        is_copy = os.path.isfile(place / DATABASE_NAME)
        is_same = is_copy and find_file_id(place / DATABASE_NAME) == find_file_id(new_place / DATABASE_NAME)
        if is_left_over or is_same:
            break
        if not is_copy or any(file.path.is_relative_to(old_folder) for file in files):
            return new_place, old_folder
    return place, None


def _find_download_folder(folder: Path, setting: Any, old_folder: PurePath | None, files: Iterable[_SavedFile]) -> Path:
    place = _place_of_setting(folder, setting)
    if not isinstance(setting, str) or not _is_whole(setting) or (_is_inside(place, folder) and os.path.isdir(place)):
        return place
    old_place = _read_path(setting)
    if old_folder is not None and old_place.is_relative_to(old_folder):
        new_place = folder.joinpath(*_parts_below(old_place, old_folder))
        return new_place if os.path.isdir(new_place) or not os.path.isdir(place) else place
    files_there = [file for file in files if file.path.is_relative_to(old_place)]
    # As long as one of its files is there, the setting is the wish of the user.
    if any(os.path.isfile(file.saved_to) for file in files_there):
        return place
    numbers_of_files = Counter()
    for possible_old_folder in (old_place, *old_place.parents):
        new_place = folder.joinpath(*_parts_below(old_place, possible_old_folder))
        if os.path.isdir(new_place):
            numbers_of_files[new_place] = sum(
                os.path.isfile(new_place.joinpath(*_parts_below(file.path, old_place))) for file in files_there
            )
    new_place, number = next(iter(numbers_of_files.most_common(1)), (place, 0))
    return new_place if number else place


def _find_old_folders(
    files: Iterable[_SavedFile], downloads: Path, names: set[str]
) -> dict[PurePath, list[_SavedFile]]:
    "@return: With all files that were there, also those that are not in `downloads`"
    votes = Counter()
    for file in files:
        for old_folder in file.path.parents[_MIN_COMMON_PARTS - 1 :]:
            below = _parts_below(file.path, old_folder)
            if _comparable_name(below[0]) in names and os.path.isfile(downloads.joinpath(*below)):
                votes[old_folder] += 1
    files_of_folders = {}
    remaining = list(files)
    for old_folder in sorted(votes, key=lambda folder: (-votes[folder], len(folder.parts))):
        files_there = [file for file in remaining if file.path.is_relative_to(old_folder)]
        if files_there:
            files_of_folders[old_folder] = files_there
            remaining = [file for file in remaining if not file.path.is_relative_to(old_folder)]
    return files_of_folders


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


def _is_in_place(path: PurePath, folder: Path, names: set[str]) -> bool:
    "Also if the file was deleted. The names tell a folder that was moved one level up."
    if not _is_inside(path, folder):
        return False
    first_name = comparable_path(path)[len(comparable_path(folder)) :].split(os.sep)[0]
    return _comparable_name(first_name) in names


def _names_in(folder: Path) -> set[str]:
    try:
        return {_comparable_name(name) for name in os.listdir(folder)}
    except OSError:
        return set()


def _comparable_name(name: str) -> str:
    return unicodedata.normalize('NFC', name).casefold()
