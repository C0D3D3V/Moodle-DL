"""Finds the file that an earlier sync saved, before it is moved or renamed."""

import itertools
import os
from collections.abc import Iterator
from dataclasses import dataclass

from moodle_dl.database import StateRecorder
from moodle_dl.path_identity import find_file_id
from moodle_dl.types import File
from moodle_dl.utils import PathTools as PT


def is_same_folder(folder: str, other_folder: str) -> bool:
    return _identify_folder(PT.absolute_path(folder)) == _identify_folder(PT.absolute_path(other_folder))


def _identify_folder(absolute_path: str) -> tuple[int, int] | str:
    return find_file_id(absolute_path) or os.path.normcase(absolute_path)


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
        if file.replaces_error_answer:
            return self._claim_place_of_error_answer(old_file)
        others = self._other_entries_at(path, old_file)
        owner = self._find_last_to_take(path) if others and file.has_renamed_activity else None
        if owner is not None and owner.file_id == old_file.file_id:
            others = []
        is_at_old_path = os.path.isfile(path)

        if file.moved and new_path is not None:
            is_unchanged_at_old_path = not others and self._is_as_downloaded(path, old_file)
            # Older versions moved a file without storing it, and a run can be interrupted between the two steps. What
            # is at the old path then can be a part of another file.
            if not is_unchanged_at_old_path and (moved_path := self._claim_moved_file(file, new_path)):
                return PreviousPlace('' if others else path, moved_path)
            is_other_file_at_new_path = os.path.isfile(new_path) and not self.is_stored(new_path)
            if (
                not is_unchanged_at_old_path
                and is_other_file_at_new_path
                and not file.has_renamed_activity
                and self._can_be_incomplete(path, file)
            ):
                # The file at the new path can be the moved one with changes of the student.
                return PreviousPlace('' if others else path)

        if owner is not None and others:
            return PreviousPlace()

        if others:
            # yt-dlp saves the same video only once.
            is_same_content = file.view_logging_mod is not None or all(
                old_file.content_fileurl and entry.content_fileurl == old_file.content_fileurl for entry in others
            )
            return PreviousPlace(current_path=path if is_at_old_path and is_same_content else '', is_shared=True)
        return PreviousPlace(path, path if is_at_old_path else '')

    def _claim_place_of_error_answer(self, old_file: File) -> PreviousPlace:
        "Nobody needs the message or an unfinished file, so the first file gets its name."
        path = old_file.saved_to
        place = self._place_of(path)
        if place in self._claimed_places or old_file.is_other_file_at_path:
            return PreviousPlace()
        self._claimed_places.add(place)
        return PreviousPlace(path, path if os.path.isfile(path) else '')

    def is_stored(self, path: str) -> bool:
        return bool(self._get_entries_at(path))

    def _find_last_to_take(self, path: str) -> File | None:
        """
        A download and a move only take a free path. So the file of every other entry was gone before.
        @return: The entry whose file is at the path, None if the entries can share one file
        """
        entries = [entry for entry in self._get_entries_at(path) if not entry.deleted]
        if not entries:
            return None
        last_entry = max(entries, key=lambda entry: entry.file_id)
        addresses = {entry.content_fileurl for entry in entries if entry.content_fileurl}
        has_shared_file = len(addresses) < sum(bool(entry.content_fileurl) for entry in entries)
        # Without a time, the entry was stored without a download. And yt-dlp saves the same video only once.
        is_unsure = last_entry.time_stamp == 0 or any(
            entry.module_modname.startswith(('url', 'index_mod', 'cookie_mod')) for entry in entries
        )
        return None if has_shared_file or is_unsure else last_entry

    def _other_entries_at(self, path: str, old_file: File) -> list[File]:
        was_downloaded = old_file.time_stamp > 0 or self._is_as_downloaded(path, old_file)
        return [
            entry
            for entry in self._get_entries_at(path)
            if entry.file_id != old_file.file_id
            # A download only takes a free path, so the file of an older deleted entry was gone before.
            and not (was_downloaded and entry.deleted and entry.file_id < old_file.file_id)
        ]

    def _claim_moved_file(self, file: File, new_path: str) -> str | None:
        "@return: Where an earlier run has moved the file, None if nothing tells it"
        # Without a time, nothing shows that it is the file. But if it is gone from its old path, and an interrupted run
        # can have moved it, a file of the same name in the folder of the same activity is most likely the one.
        is_probably_moved = (
            file.has_renamed_activity and file.content_timemodified == 0 and not os.path.exists(file.old_file.saved_to)
        )
        candidates = [path for path in self._find_files_named_like(new_path) if not self.is_stored(path)]
        # Two files of the same name can have moved here, and nothing tells which one kept the name.
        if len(candidates) != 1 or not (is_probably_moved or self._is_as_downloaded(candidates[0], file)):
            return None
        place = self._place_of(candidates[0])
        if place in self._claimed_places:
            return None
        self._claimed_places.add(place)
        return candidates[0]

    @staticmethod
    def _find_files_named_like(path: str) -> Iterator[str]:
        "The path, and those with a number that a file gets if its name is taken"
        numbered_path = path
        for number in itertools.count(1):
            if not os.path.isfile(numbered_path):
                return
            yield numbered_path
            numbered_path = PT.get_numbered_path(path, number)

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
            and (file.content_type in ('html', 'description') or file.content_filesize == found.st_size > 0)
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
