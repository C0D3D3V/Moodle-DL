"""
What the database knows about files that were downloaded earlier. Who deletes files or forgets them holds the lock of
the run, see run_lock.py.
"""

import logging
import os
from collections.abc import Iterable
from typing import NamedTuple

from moodle_dl.core.moved_folder import find_move
from moodle_dl.core.session import Session
from moodle_dl.file_naming import NAMING_IN_LISTS
from moodle_dl.moodle.mods import belongs_to_a_switched_off_option
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.path_identity import PathsInUse
from moodle_dl.types import Course, File


class DeletionResult(NamedTuple):
    deleted_files: int
    deleted_entries: int
    # The log has the reason for each of them.
    kept_files: int


def load_missing_files(session: Session) -> list[Course]:
    """
    The current files that are not on the disk, without those of courses, sections and kinds that are switched off,
    and without what the filters for file types, sizes and cookies leave out.
    """
    courses = session.open_database().get_stored_files(NAMING_IN_LISTS)
    # First, because filter_courses() keeps a link that several texts share only for the oldest activity.
    for course in courses:
        course.files = [
            file for file in course.files if not belongs_to_a_switched_off_option(session.config, course.id, file)
        ]
    courses = MoodleService(session.config, session.opts).add_options_to_courses(courses)
    courses = MoodleService.filter_courses(courses, session.config)
    for course in courses:
        course.files = [file for file in course.files if not os.path.exists(file.saved_to)]
    return [course for course in courses if course.files]


def are_paths_settled(session: Session) -> bool:
    "Otherwise the paths, or even the database, can belong to another folder. See moved_folder.py"
    move = find_move(session)
    return move is None or move.can_wait


def _are_paths_settled(session: Session) -> bool:
    if are_paths_settled(session):
        return True
    logging.warning('Nothing was changed, because the paths can lead to files of another folder. Scan first.')
    return False


def forget_files(session: Session, files: Iterable[File]) -> None:
    """
    Removes their entries, and nothing from the disk. The next scan finds them like new files. Only a full sync brings
    back a single attachment of a forum post or an old calendar event, because a normal one asks only for new ones.
    In a folder that was moved or copied nothing happens before the paths are corrected.
    """
    files = _check_entries(files)
    if _are_paths_settled(session):
        session.open_database().batch_delete_files_from_db(files)


def load_old_files(session: Session) -> list[Course]:
    "The copies that a newer version has replaced"
    return session.open_database().get_old_files()


def delete_old_files(session: Session, files: Iterable[File]) -> DeletionResult:
    """
    Deletes the files and their entries. A file that a current entry names stays, and so does the entry of each file
    that was not deleted. In a folder that was moved or copied nothing is deleted before the paths are corrected.
    @param files: From load_old_files()
    """
    files = _check_entries(files)
    if not _are_paths_settled(session):
        return DeletionResult(0, 0, len(files))
    move = find_move(session)
    database = session.open_database()
    # A sync can have changed the entries since the files were listed.
    paths_in_use = PathsInUse(entry.saved_to for entry in database.get_current_entries())
    deleted_files = 0
    settled_files = []
    for file in files:
        if paths_in_use.contain(file.saved_to):
            logging.warning('%r was not deleted, because it can be the current version of a file', file.saved_to)
            continue
        if move is not None and not move.is_file_here(file.saved_to):
            logging.warning('%r was not deleted, because it is not in this folder', file.saved_to)
            continue
        if os.path.exists(file.saved_to):
            try:
                os.remove(file.saved_to)
            except OSError as err:
                logging.warning('Failed to delete %r: %s', file.saved_to, err)
                continue
            deleted_files += 1
        elif file.saved_to != '' and not os.path.isdir(os.path.dirname(file.saved_to)):
            logging.warning('%r was not deleted, because its folder is not there', file.saved_to)
            continue
        settled_files.append(file)
    database.batch_delete_files_from_db(settled_files)
    return DeletionResult(deleted_files, len(settled_files), len(files) - len(settled_files))


def _check_entries(files: Iterable[File]) -> list[File]:
    files = list(files)
    if not all(isinstance(file, File) and file.file_id is not None for file in files):
        raise ValueError('files must be entries of the database')
    return files
