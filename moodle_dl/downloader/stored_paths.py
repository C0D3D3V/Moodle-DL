"""Finds the file that an earlier sync saved, before it is moved or renamed."""

import logging
import os
from dataclasses import dataclass

from moodle_dl.database import StateRecorder
from moodle_dl.path_identity import find_file_id
from moodle_dl.types import Course, File
from moodle_dl.utils import PathTools as PT


def is_same_folder(folder: str, other_folder: str) -> bool:
    return _identify_folder(PT.absolute_path(folder)) == _identify_folder(PT.absolute_path(other_folder))


def _identify_folder(absolute_path: str) -> tuple[int, int] | str:
    return find_file_id(absolute_path) or os.path.normcase(absolute_path)


def complete_interrupted_moves(database: StateRecorder, download_path: str) -> None:
    "A run can be killed after a file has its new place and before its entry has the new path."
    moves = database.get_planned_moves()
    stored_paths = StoredPaths(database, download_path)
    for move in moves:
        if os.path.exists(move.old_path):
            database.forget_planned_move(move)
        elif any(stored_paths.is_out_of_reach(path, move.file_id) for path in (move.old_path, move.new_path)):
            continue
        elif os.path.isfile(move.new_path) and not stored_paths.is_stored(move.new_path):
            database.complete_planned_move(move)
        else:
            database.forget_planned_move(move)


def _stat_if_there(path: str) -> os.stat_result | None:
    "Raises OSError if nothing tells whether it is there"
    try:
        return os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None


@dataclass(frozen=True)
class PreviousPlace:
    # Saved pages can link to this path, also if the student removed the file.
    path_in_links: str = ''
    # Empty if the file is gone, or if nothing tells whose file is there.
    current_path: str = ''
    # Other entries need the file too, so it has to stay where it is.
    is_shared: bool = False
    # The file is not at its path. It can still exist, or only its activity has a new name.
    has_to_wait: bool = False


class StoredPaths:
    """
    Knows which database entries name a path. Several can name the same one in archives of older versions and after
    --without-downloading-files. Then nothing tells whose file is there.
    """

    # FAT stores times in steps of two seconds.
    MAX_TIME_DIFFERENCE_SECONDS = 2

    def __init__(self, database: StateRecorder, download_path: str):
        self._database = database
        self._download_path = download_path
        self._entries_at: dict[tuple, list[File]] | None = None
        # By the folder of the course. None if no entry has its file there.
        self._oldest_ids_on_disk: dict[str, int | None] = {}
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
        if (others or file.has_renamed_activity) and self._has_file_of(old_file):
            return PreviousPlace(path, path)
        if file.has_renamed_activity and file.moved:
            return PreviousPlace(has_to_wait=True)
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

        gets_another_place = file.moved or file.has_renamed_activity
        if gets_another_place and path and not is_at_old_path and self.is_out_of_reach(path, old_file.file_id):
            return PreviousPlace(has_to_wait=True)

        if others:
            # yt-dlp saves the same video only once.
            is_same_content = file.view_logging_mod is not None or all(
                old_file.content_fileurl and entry.content_fileurl == old_file.content_fileurl for entry in others
            )
            return PreviousPlace(current_path=path if is_at_old_path and is_same_content else '', is_shared=True)
        return PreviousPlace(path, path if is_at_old_path else '')

    def is_out_of_reach(self, path: str, file_id: int) -> bool:
        """
        @param path: Where no file is
        @return: Whether the one of the entry can still exist. Without its drive, there is an error, a link that leads
            nowhere, or a folder that is empty or has only files that arrived since then.
        """
        path = PT.absolute_path(path)
        place = path
        try:
            # Unlike exists(), stat() tells a missing file from one that can not be read.
            while not _stat_if_there(place):
                # A link that leads nowhere, or a drive letter of Windows without its drive
                if os.path.lexists(place) or os.path.dirname(place) == place:
                    return True
                place = os.path.dirname(place)
            if os.path.islink(place) and os.path.isdir(place) and not os.listdir(place):
                return True
        except (OSError, ValueError):
            return True
        course_folder = self._find_folder_of_course(path)
        if place in (path, os.path.dirname(path)) and place != course_folder:
            return False
        oldest_id = self._find_oldest_id_on_disk(course_folder)
        return oldest_id is None or oldest_id > file_id

    def _find_folder_of_course(self, path: str) -> str:
        "@return: The download folder, if the path is not in it"
        download_path = PT.absolute_path(self._download_path)
        if not path.startswith(os.path.join(download_path, '')):
            return download_path
        return os.path.join(download_path, os.path.relpath(path, download_path).split(os.sep)[0])

    def _find_oldest_id_on_disk(self, folder: str) -> int | None:
        if folder not in self._oldest_ids_on_disk:
            entries = [
                entry
                for entry in self._database.get_current_entries()
                if PT.absolute_path(entry.saved_to).startswith(os.path.join(folder, ''))
            ]
            entries.sort(key=lambda entry: entry.file_id)
            self._oldest_ids_on_disk[folder] = next(
                (entry.file_id for entry in entries if os.path.isfile(entry.saved_to)), None
            )
        return self._oldest_ids_on_disk[folder]

    def leave_out_waiting_moves(self, changes: list[Course]) -> list[Course]:
        """
        @return: The changes without files of renamed activities that are not at their path. Nothing is downloaded for a
            new name, and their entries stay as they are, so they move as soon as they are back.
        """
        for course in changes:
            waiting = {
                id(file): file.old_file.saved_to
                for file in course.files
                if file.moved and file.has_renamed_activity and not self._has_file_of(file.old_file)
            }
            course.files = [file for file in course.files if id(file) not in waiting]
            if waiting:
                logging.info(
                    '%d files of renamed activities in %r are not at their path. They move as soon as they are back.'
                    ' The first one is %r',
                    len(waiting),
                    course.fullname,
                    next(iter(waiting.values())),
                )
        return [course for course in changes if course.files]

    def _has_file_of(self, entry: File) -> bool:
        """
        A download and a move only take a free path. So of several entries with one path, the file belongs to the last
        one, and the files of the others were gone before.
        """
        if not os.path.isfile(entry.saved_to):
            return False
        others = self._other_entries_at(entry.saved_to, entry)
        if not others:
            return True
        entries = [entry, *others]
        addresses = {other.content_fileurl for other in entries if other.content_fileurl}
        can_share_a_file = len(addresses) < sum(bool(other.content_fileurl) for other in entries) or any(
            # yt-dlp saves the same video only once.
            other.module_modname.startswith(('url', 'index_mod', 'cookie_mod'))
            for other in entries
        )
        # Without a time, the entry was stored without a download.
        return (
            not can_share_a_file and entry.time_stamp > 0 and entry.file_id == max(other.file_id for other in entries)
        )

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
