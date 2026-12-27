"""Finds the file that an earlier sync saved, before it is moved or renamed."""

import os
from dataclasses import dataclass

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.error_answers import is_saved_error_answer
from moodle_dl.types import File
from moodle_dl.utils import PathTools as PT


def is_same_folder(folder: str, other_folder: str) -> bool:
    return _identify_folder(PT.absolute_path(folder)) == _identify_folder(PT.absolute_path(other_folder))


def _identify_folder(absolute_path: str) -> tuple[int, int] | str:
    try:
        found = os.stat(absolute_path)
    except (OSError, ValueError):
        return os.path.normcase(absolute_path)
    # Some network drives on Windows have no file ids and report 0 for every folder.
    return (found.st_dev, found.st_ino) if found.st_ino else os.path.normcase(absolute_path)


@dataclass(frozen=True)
class PreviousPlace:
    # Saved pages can link to this path, also if the student removed the file.
    path_in_links: str = ''
    # Empty if the file is gone, or if nothing tells whose file is there.
    current_path: str = ''
    # Other entries need the file too, so it has to stay where it is.
    is_shared: bool = False


class StoredPaths:
    """
    Knows which database entries name a path. Several can name the same one in archives of older versions and after
    --without-downloading-files. Then nothing tells whose file is there.
    """

    # FAT stores times in steps of two seconds.
    MAX_TIME_DIFFERENCE_SECONDS = 2

    def __init__(self, database: StateRecorder):
        self._database = database
        self._entries_at: dict[tuple, list[File]] | None = None
        self._claimed_places: set[tuple] = set()
        self._ids_of_folders: dict[str, tuple[int, int] | str] = {}

    def claim_previous_place(self, file: File, new_path: str | None) -> PreviousPlace:
        """
        @param new_path: Where the file would be saved now, None if its name is not known before the download
        @return: Where the old version of the file is. No other file of this run gets the same place at its new path.
        """
        old_file = file.old_file
        if old_file is None:
            return PreviousPlace()
        path = old_file.saved_to
        others = self._other_entries_at(path, old_file)
        if file.replaces_error_answer:
            return self._claim_place_of_error_answer(path, is_shared=bool(others))
        is_at_old_path = os.path.isfile(path)

        if file.moved and new_path is not None:
            is_unchanged_at_old_path = not others and self._is_as_downloaded(path, old_file)
            # Older versions moved a file without storing it, and a run can be interrupted between the two steps. What
            # is at the old path then can be a part of another file.
            if not is_unchanged_at_old_path and self._claim_moved_file(file, new_path):
                return PreviousPlace('' if others else path, new_path)
            is_other_file_at_new_path = os.path.isfile(new_path) and not self.is_stored(new_path)
            if not is_unchanged_at_old_path and is_other_file_at_new_path and self._can_be_incomplete(path, file):
                # The file at the new path can be the moved one with changes of the student.
                return PreviousPlace('' if others else path)

        if others:
            # yt-dlp saves the same video only once.
            is_same_content = file.view_logging_mod is not None or all(
                old_file.content_fileurl and entry.content_fileurl == old_file.content_fileurl for entry in others
            )
            return PreviousPlace(current_path=path if is_at_old_path and is_same_content else '', is_shared=True)
        return PreviousPlace(path, path if is_at_old_path else '')

    def _claim_place_of_error_answer(self, path: str, is_shared: bool) -> PreviousPlace:
        "Nobody needs the message, so the first file gets its name. If it is gone, another entry has its file there."
        place = self._place_of(path)
        if place in self._claimed_places or (is_shared and not is_saved_error_answer(path)):
            return PreviousPlace()
        self._claimed_places.add(place)
        return PreviousPlace(path, path if os.path.isfile(path) else '')

    def is_stored(self, path: str) -> bool:
        return bool(self._get_entries_at(path))

    def _other_entries_at(self, path: str, old_file: File) -> list[File]:
        was_downloaded = old_file.time_stamp > 0 or self._is_as_downloaded(path, old_file)
        return [
            entry
            for entry in self._get_entries_at(path)
            if entry.file_id != old_file.file_id
            # A download only takes a free path, so the file of an older deleted entry was gone before.
            and not (was_downloaded and entry.deleted and entry.file_id < old_file.file_id)
        ]

    def _claim_moved_file(self, file: File, new_path: str) -> bool:
        place = self._place_of(new_path)
        # With a numbered file next to it, two files of the same name can have moved here, and nothing tells which one
        # kept the name.
        if (
            not self._is_as_downloaded(new_path, file)
            or self.is_stored(new_path)
            or place in self._claimed_places
            or os.path.exists(PT.get_numbered_path(new_path, 1))
        ):
            return False
        self._claimed_places.add(place)
        return True

    @classmethod
    def _is_as_downloaded(cls, path: str, file: File) -> bool:
        "The time is set when a download is complete. The size of a generated page is not the one Moodle lists."
        try:
            found = os.stat(path)
        except (OSError, ValueError):
            return False
        return (
            os.path.isfile(path)
            and file.content_timemodified > 0
            and abs(found.st_mtime - file.content_timemodified) < cls.MAX_TIME_DIFFERENCE_SECONDS
            and (file.content_type == 'html' or file.content_filesize == found.st_size > 0)
        )

    @staticmethod
    def _can_be_incomplete(path: str, file: File) -> bool:
        return (
            os.path.isfile(path)
            and isinstance(file.content_filesize, int)
            and os.path.getsize(path) < file.content_filesize
        )

    def _get_entries_at(self, path: str) -> list[File]:
        if self._entries_at is None:
            self._entries_at = {}
            for entry in self._database.get_current_entries():
                self._entries_at.setdefault(self._place_of(entry.saved_to), []).append(entry)
        return self._entries_at.get(self._place_of(path), [])

    def _place_of(self, path: str) -> tuple:
        "Equal for all spellings of a folder, because not every file system tells upper and lower case apart."
        folder, name = os.path.split(PT.absolute_path(path))
        if folder not in self._ids_of_folders:
            self._ids_of_folders[folder] = _identify_folder(folder)
        return self._ids_of_folders[folder], os.path.normcase(name)
