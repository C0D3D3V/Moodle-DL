"""
yt-dlp finds out the name of a video only while it works, and with some of its options it writes over a file with this
name. Such a file can belong to the student, so it gets `_old` first.
"""

import logging
import os
from collections.abc import Callable

from moodle_dl.downloader.file_work import is_start_of
from moodle_dl.downloader.stored_paths import StoredPaths
from moodle_dl.utils import PathTools as PT


class ForeignFiles:
    "For one call of yt-dlp"

    def __init__(self, stored_paths: StoredPaths, is_surely_foreign: Callable[[str], bool] = lambda _path: False):
        "@param is_surely_foreign: Whether a file is not the video, although yt-dlp would take it for the complete one"
        self._stored_paths = stored_paths
        self._is_surely_foreign = is_surely_foreign
        # By the new path
        self._first_paths: dict[str, str] = {}

    def make_way(self, path: str, will_be_replaced: bool) -> None:
        "@raise OSError: The file is still at the path, so nothing may be written there"
        if os.path.isfile(path) and not self._stored_paths.is_ours(path):
            if not will_be_replaced and not self._is_surely_foreign(path):
                return
            new_path = PT.get_unused_path_of_old_version(path)
            os.rename(path, new_path)
            self._first_paths[new_path] = path
        self._stored_paths.new_paths.add(path)

    def tidy_up(self) -> None:
        "After yt-dlp has ended. A renamed file goes only if its whole content is the start of the new one."
        for renamed_path, path in self._first_paths.items():
            try:
                if not os.path.lexists(path):
                    os.rename(renamed_path, path)
                    self._stored_paths.new_paths.discard(path)
                elif is_start_of(renamed_path, path):
                    os.remove(renamed_path)
            except OSError as err:
                logging.warning('%r keeps its new name %r: %s', path, renamed_path, err)
        self._first_paths.clear()
