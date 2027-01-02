"""
Repairs what a run leaves that was killed or lost its power while it replaced a file by its new version. Without it, the
database would name the unfinished new version as the old one. All rules for this are here, see docs/architecture.md.

The old version is stored with its new name directly after the rename, together with its first path. While the database
has this note, the file at the first path can be unfinished or belong to the student, and only its content tells which.
"""

import functools
import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.file_work import finish_in_thread
from moodle_dl.types import File
from moodle_dl.utils import PathTools as PT


def undo_interrupted_renames(database: StateRecorder, is_stored: Callable[[str], bool]) -> None:
    "The process ended after the old version got its name back, but before its entry did."
    for old_file, first_path in database.get_unfinished_replacements():
        if os.path.isfile(first_path) and not is_stored(first_path) and not os.path.lexists(old_file.saved_to):
            old_file.saved_to = first_path
            database.store_path_of_old_version(old_file, None)


def is_unfinished_replacement(database: StateRecorder, file: File) -> bool:
    return file.old_file is not None and file.old_file.file_id in _get_first_paths(database)


def _get_first_paths(database: StateRecorder) -> dict[int, str]:
    return {entry.file_id: first_path for entry, first_path in database.get_unfinished_replacements()}


class CrashCleanup:
    "For all files of one run"

    def __init__(self, database: StateRecorder, is_stored: Callable[[str], bool], new_paths: set[str]):
        "@param new_paths: Of the files that this run creates. It grows during the run."
        self.database = database
        self.is_stored = is_stored
        self.new_paths = new_paths

    @functools.cached_property
    def first_paths(self) -> dict[int, str]:
        "By the file_id of an old version"
        return _get_first_paths(self.database)

    def for_file(self, file: File) -> 'CrashCleanupOfFile':
        return CrashCleanupOfFile(self, file)


class CrashCleanupOfFile:
    def __init__(self, run: CrashCleanup, file: File):
        self._run = run
        self._file = file
        # Empty if no ended run has renamed the old version
        self.first_path = run.first_paths.get(file.old_file.file_id, '') if file.old_file else ''
        # By the temporary path of a file
        self._wanted_paths: dict[str, str] = {}

    def store_rename(self, path_before: str, first_path: str | None) -> None:
        """
        Call it directly after the old version was renamed.
        @param first_path: None if the old version got it back
        @raise Exception: The old version has its name from before again
        """
        old_file = self._file.old_file
        if self._file.replaces_error_answer:
            # The repair of a saved error message starts again from its first path.
            return
        try:
            self._run.database.store_path_of_old_version(old_file, first_path)
        except Exception:
            shutil.move(old_file.saved_to, path_before)
            old_file.saved_to = path_before
            raise

    def take_path(self, wanted_path: str) -> str | None:
        """
        @return: None if no ended run can have left a file there. Otherwise a temporary path, because only the complete
            new version can tell whether the file is unfinished. An empty one is replaced at once.
        """
        if not self.first_path:
            return None
        path = PT.get_path_as_saved(wanted_path)
        number = 0
        paths_of_others = {*self._run.first_paths.values()} - {self.first_path} | self._run.new_paths
        while path in paths_of_others or self._run.is_stored(path):
            number += 1
            path = PT.get_numbered_path(wanted_path, number)
        if not os.path.isfile(path) or os.path.islink(path):
            return None
        if os.path.getsize(path) > 0:
            # The same in each run, so a run that ends here too leaves nothing else.
            name = f'.moodle-dl-{self._file.old_file.file_id}-{len(self._wanted_paths)}'
            temporary_path = str(Path(path).with_name(name))
            self._wanted_paths[temporary_path] = path
            path = temporary_path
        PT.remove_file(path)
        return path

    def final_path_of(self, path: str) -> str:
        return self._wanted_paths.get(path, path)

    async def finish(self, created_files: set[str], find_unused_path: Callable[[str], str]) -> None:
        """
        Call it when the new version is complete, before it is stored. A file that an ended run left is replaced only
        if its whole content is the start of the new one, so nothing of the student is lost.
        """
        await finish_in_thread(flush_to_disk, self._file.saved_to)
        for path, wanted_path in self._wanted_paths.items():
            if path not in created_files:
                continue
            if os.path.lexists(wanted_path) and not await finish_in_thread(_is_start_of, wanted_path, path):
                wanted_path = find_unused_path(wanted_path)
            os.replace(path, wanted_path)
            created_files ^= {path, wanted_path}
            if self._file.saved_to == path:
                self._file.saved_to = wanted_path


def flush_to_disk(path: str) -> None:
    "Otherwise the database can name a file that is empty after a power failure."
    try:
        # Windows flushes only a file that is open for writing.
        file = open(path, 'r+b' if sys.platform == 'win32' else 'rb')
    except OSError:
        return
    with file:
        PT.flush_to_disk(file)


def _is_start_of(path: str, other_path: str) -> bool:
    with open(path, 'rb') as file, open(other_path, 'rb') as other_file:
        while piece := file.read(1024 * 1024):
            if piece != other_file.read(len(piece)):
                return False
    return True
