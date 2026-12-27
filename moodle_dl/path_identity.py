"""Tells whether two paths lead to the same file on disk, however they are spelled."""

import os
from collections.abc import Iterable

from moodle_dl.utils import PathTools as PT


class PathsInUse:
    "In doubt a path counts as used, because the caller wants to delete what is there."

    def __init__(self, paths: Iterable[str]):
        self._ids: set[tuple[int, int]] = set()
        self._paths_by_name: dict[str, set[str]] = {}
        for path in paths:
            file_id = _find_file_id(path)
            if file_id is not None:
                self._ids.add(file_id)
            spelling = _normalize(path)
            self._paths_by_name.setdefault(os.path.basename(spelling), set()).add(spelling)

    def contain(self, path: str) -> bool:
        if _find_file_id(path) in self._ids:
            return True
        spelling = _normalize(path)
        return any(_can_be_same(spelling, other) for other in self._paths_by_name.get(os.path.basename(spelling), ()))


def _find_file_id(path: str) -> tuple[int, int] | None:
    try:
        found = os.stat(path)
    except (OSError, ValueError):
        return None
    # Some network drives on Windows have no file ids and report 0 for every file.
    return (found.st_dev, found.st_ino) if found.st_ino else None


def _normalize(path: str) -> str:
    "Without upper case, because not every file system tells it apart. A relative path stays relative."
    normalized = os.path.normpath(path.removeprefix(PT.LONG_PATH_PREFIX)).replace(os.sep, '/').casefold()
    while normalized.startswith('../'):
        normalized = normalized.removeprefix('../')
    return normalized


def _can_be_same(path: str, other_path: str) -> bool:
    # A relative path was stored by a run in another folder, which nobody knows any more.
    return path == other_path or path.endswith('/' + other_path) or other_path.endswith('/' + path)
