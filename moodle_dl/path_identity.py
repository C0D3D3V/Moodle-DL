"""Tells whether two paths lead to the same file on disk, however they are spelled."""

import os
import posixpath
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from moodle_dl.utils import PathTools as PT


def find_file_id(path: str) -> tuple[int, int] | None:
    "@return: Equal for all paths to one file or folder, None if there is nothing or nothing tells"
    try:
        found = os.stat(path)
    except (OSError, ValueError):
        return None
    # Some network drives on Windows have no file ids and report 0 for everything.
    return (found.st_dev, found.st_ino) if found.st_ino else None


def is_same_file(path: str, other: str) -> bool:
    "@return: Also False if a network drive has no ids that tell it"
    file_id = find_file_id(path)
    return os.path.normpath(path) == os.path.normpath(other) or file_id is not None and file_id == find_file_id(other)


def is_same_folder(folder: Path, other: Path) -> bool:
    return normal_path(folder) == normal_path(other)


def normal_path(folder: Path) -> str:
    "The same for each spelling of a folder, also if it does not exist"
    return os.path.normcase(os.path.realpath(folder))


class PathsInUse:
    """
    In doubt a path counts as used, because the caller wants to delete what is there. A run in a container, on another
    computer or in another folder stores other paths for the same files, so their ends are compared too.
    """

    # A file of a course without sub folders has only the folder of the course and its name in common.
    COMPARED_PARTS = 2

    def __init__(self, paths: Iterable[str]):
        self._ids: set[tuple[int, int]] = set()
        self._paths_by_name: dict[str, list[_KnownPath]] = {}
        self._absolute_paths: set[str] = set()
        for path in paths:
            self._absolute_paths.add(PT.absolute_path(path))
            known_path = _KnownPath.read(path)
            if known_path.file_id is not None:
                self._ids.add(known_path.file_id)
            self._paths_by_name.setdefault(known_path.parts[-1], []).append(known_path)

    def contain(self, path: str) -> bool:
        # Some network drives give a file another id from time to time.
        if PT.absolute_path(path) in self._absolute_paths:
            return True
        asked_path = _KnownPath.read(path)
        return asked_path.file_id in self._ids or any(
            not asked_path.is_surely_another_file(known_path) and asked_path.has_same_end(known_path)
            for known_path in self._paths_by_name.get(asked_path.parts[-1], ())
        )


class _KnownPath(NamedTuple):
    file_id: tuple[int, int] | None
    is_absolute: bool
    # Without upper case and with one form of umlauts, because not every file system tells them apart
    parts: list[str]

    @classmethod
    def read(cls, path: str) -> '_KnownPath':
        spelling = path.removeprefix(PT.LONG_PATH_PREFIX).replace('\\', '/')
        normalized = unicodedata.normalize('NFC', posixpath.normpath(spelling)).casefold()
        parts = [part for part in normalized.split('/') if part not in ('', '..')]
        return cls(find_file_id(path), os.path.isabs(path), parts or [''])

    def is_surely_another_file(self, other: '_KnownPath') -> bool:
        "A relative path can lead to a file of another download folder now."
        return (
            self.is_absolute
            and other.is_absolute
            and self.file_id is not None
            and other.file_id is not None
            and self.file_id != other.file_id
        )

    def has_same_end(self, other: '_KnownPath') -> bool:
        length = min(PathsInUse.COMPARED_PARTS, len(self.parts), len(other.parts))
        return self.parts[-length:] == other.parts[-length:]
