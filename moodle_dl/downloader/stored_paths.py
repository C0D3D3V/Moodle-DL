"""Finds the file that an earlier sync saved, before it is moved or renamed."""

import functools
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


def complete_interrupted_moves(database: StateRecorder) -> None:
    """
    A run can be killed after a file has its new place and before its entry has the new path. A note whose file is at
    neither path stays, because the drive can be missing.
    """
    stored_paths = StoredPaths(database)
    for move in database.get_planned_moves():
        if os.path.exists(move.old_path):
            database.forget_planned_move(move)
        elif os.path.isfile(move.new_path) and not stored_paths.is_stored(move.new_path):
            # The path was free when the move was noted.
            database.complete_planned_move(move)
    for old_file, first_path in database.get_unfinished_replacements():
        has_first_name = os.path.isfile(first_path) and not stored_paths.is_stored(first_path)
        if has_first_name and not os.path.lexists(old_file.saved_to):
            old_file.saved_to = first_path
            database.store_new_path(old_file)


def _stat_if_there(path: str) -> os.stat_result | None:
    "Raises OSError if nothing tells whether it is there"
    try:
        return os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None


def _is_link_without_file(entry: File) -> bool:
    "Without shortcuts, a link that leads to no file has only an entry. Each file of a link gets an extension."
    return entry.module_modname.startswith('url') and entry.saved_to.endswith('.')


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

    def __init__(self, database: StateRecorder):
        self._database = database
        self._entries_at: dict[tuple, list[File]] | None = None
        self._claimed_places: set[tuple] = set()
        self._ids_of_moved_entries: set[int] = set()
        # Of the files that this run creates
        self.new_paths: set[str] = set()
        self._ids_of_folders: dict[str, tuple[int, int] | str] = {}

    def claim_previous_place(self, file: File, new_path: str | None) -> PreviousPlace:
        """
        What happens to the file depends on what is new on Moodle and on whether the old file is at its path:

        | New on Moodle        | It is there            | It is gone             | It is out of reach      |
        |----------------------|------------------------|------------------------|-------------------------|
        | name of the activity | moves                  | waits quietly          | waits quietly           |
        | name and section     | moves                  | waits quietly          | waits quietly           |
        | section              | moves                  | is downloaded          | waits with a failure    |
        | name and content     | gets `_old`, new comes | new version comes      | waits with a failure    |
        | content              | gets `_old`, new comes | new version comes      | new version comes       |

        It is gone for sure if its folder is there. Otherwise is_out_of_reach() decides.
        @param new_path: Where the file would be saved now, None if its name is not known before the download
        @return: Where the old version of the file is. No other file of this run gets the same place at its new path.
        """
        old_file = file.old_file
        if old_file is None:
            return PreviousPlace()
        path = old_file.saved_to
        if file.replaces_error_answer:
            return self._claim_place_of_error_answer(old_file)
        if file.is_move_to_new_name:
            return self._claim_for_new_name(old_file)
        others = self._other_entries_at(path, old_file)
        if others and self._has_file_of(old_file):
            return PreviousPlace(path, path)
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

        if file.gets_another_place and path and not is_at_old_path and self.is_out_of_reach(path):
            return PreviousPlace(has_to_wait=True)

        if others:
            # yt-dlp saves the same video only once.
            is_same_content = file.view_logging_mod is not None or all(
                old_file.content_fileurl and entry.content_fileurl == old_file.content_fileurl for entry in others
            )
            return PreviousPlace(current_path=path if is_at_old_path and is_same_content else '', is_shared=True)
        return PreviousPlace(path, path if is_at_old_path else '')

    def _claim_for_new_name(self, old_file: File) -> PreviousPlace:
        if self._has_file_of(old_file):
            return PreviousPlace(old_file.saved_to, old_file.saved_to)
        return PreviousPlace(has_to_wait=self._has_to_wait_for_new_name(old_file))

    def _has_to_wait_for_new_name(self, old_file: File) -> bool:
        if self._has_file_of(old_file):
            return False
        return not _is_link_without_file(old_file) or self.is_out_of_reach(old_file.saved_to)

    def is_out_of_reach(self, path: str) -> bool:
        """
        @param path: Where no file is
        @return: Whether something tells that the file can still exist: an error on the way to it, a link that leads
            nowhere, or an archive of which no file is there. If the folder of the file is there, the file is gone.
        """
        path = place = PT.absolute_path(path)
        try:
            # Unlike exists(), stat() tells a missing file from one that can not be read.
            while not _stat_if_there(place):
                # A link that leads nowhere, or a drive letter of Windows without its drive
                if os.path.lexists(place) or os.path.dirname(place) == place:
                    return True
                place = os.path.dirname(place)
        except (OSError, ValueError):
            return True
        return place not in (path, os.path.dirname(path)) and self._is_archive_away

    @functools.cached_property
    def _is_archive_away(self) -> bool:
        # An entry without a time was stored without a download.
        paths = [
            entry.saved_to
            for entry in self._database.get_current_entries()
            if entry.time_stamp > 0 and not _is_link_without_file(entry)
        ]
        return bool(paths) and not any(map(os.path.isfile, paths))

    def leave_out_waiting_moves(self, changes: list[Course]) -> list[Course]:
        """
        @return: The changes without files of renamed activities that are not at their path. Nothing is downloaded for a
            new name, and their entries stay as they are, so they move as soon as they are back.
        """
        for course in changes:
            waiting = {
                id(file): file.old_file.saved_to
                for file in course.files
                if file.is_move_to_new_name and self._has_to_wait_for_new_name(file.old_file)
            }
            course.files = [file for file in course.files if id(file) not in waiting]
            if waiting:
                logging.info(
                    '%d files of renamed activities in %r are not at their path. They move as soon as they are back.'
                    ' %s The first one is %r',
                    len(waiting),
                    course.fullname,
                    'No saved file is at its path. Is the drive with your files connected?'
                    if self._is_archive_away
                    else 'If you deleted them, nothing is to do.',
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

    def is_path_of_other_file(self, path: str, old_file: File) -> bool:
        """
        @return: Whether only another entry still names the path, also if its file is gone. Saved pages link to it
            there, so they would show the wrong file, and moves are stored only as pairs of paths, see join_moves().
            The new path in the note of a killed move counts too, or a file there could belong to two notes.
        """
        entries = self._get_entries_at(path)
        if any(entry.file_id == old_file.file_id for entry in entries):
            return False
        noted_ids = self._ids_of_planned_moves_to.get(self._place_of(path), set()) - {old_file.file_id}
        return bool(noted_ids - self._ids_of_moved_entries) or any(
            entry.file_id not in self._ids_of_moved_entries and not entry.deleted and entry.time_stamp > 0
            for entry in entries
        )

    @functools.cached_property
    def _ids_of_planned_moves_to(self) -> dict[tuple, set[int]]:
        ids: dict[tuple, set[int]] = {}
        for move in self._database.get_planned_moves():
            ids.setdefault(self._place_of(move.new_path), set()).add(move.file_id)
        return ids

    @functools.cached_property
    def first_paths(self) -> dict[int, str]:
        "By the file_id of an old version, see StateRecorder.get_unfinished_replacements()"
        return {entry.file_id: first_path for entry, first_path in self._database.get_unfinished_replacements()}

    def note_stored_move(self, old_file: File) -> None:
        self._ids_of_moved_entries.add(old_file.file_id)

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
