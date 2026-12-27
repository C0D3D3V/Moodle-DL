"""Finds the file that an earlier sync saved, before it is moved or renamed."""

import os
from collections import Counter

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.local_links import absolute_path
from moodle_dl.types import File
from moodle_dl.utils import PathTools as PT


class OldVersions:
    """
    A path of the database is used only if no other entry has the same one, because then nothing tells whose file is
    there. This happens in archives of older versions and after --without-downloading-files.
    """

    # FAT stores times in steps of two seconds.
    MAX_TIME_DIFFERENCE_SECONDS = 2

    def __init__(self, database: StateRecorder):
        self._database = database
        self._entries_per_path: Counter[str] | None = None

    def get_own_path(self, old_file: File) -> str:
        "@return: The path where the file was saved, empty if what is there can belong to another entry"
        return old_file.saved_to if self._count_entries(old_file.saved_to) <= 1 else ''

    def find_at_new_place(self, file: File, new_path: str) -> str:
        """
        Older versions moved a file without storing it, and a run can be interrupted between the two steps.
        @return: new_path if the file is already there, else empty
        """
        try:
            found = os.stat(new_path)
        except OSError:
            return ''
        is_same_file = (
            file.content_filesize == found.st_size > 0
            and file.content_timemodified > 0
            and abs(found.st_mtime - file.content_timemodified) < self.MAX_TIME_DIFFERENCE_SECONDS
        )
        if not is_same_file or not os.path.isfile(new_path) or self.is_stored(new_path):
            return ''
        # Two files with the same name can have moved here, and nothing tells which one kept the name.
        folder, name, extension = PT.get_path_parts(new_path)
        if os.path.exists(os.path.join(folder, f'{name}_01.{extension}')):
            return ''
        # Another file of this run can not claim it too.
        self._entries_per_path[absolute_path(new_path)] += 1
        return new_path

    def is_stored(self, path: str) -> bool:
        return self._count_entries(path) > 0

    def _count_entries(self, path: str) -> int:
        if self._entries_per_path is None:
            self._entries_per_path = Counter(absolute_path(row.saved_to) for row in self._database.get_current_files())
        return self._entries_per_path[absolute_path(path)]
