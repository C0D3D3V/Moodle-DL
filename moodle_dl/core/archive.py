"""
What the database knows about files that were downloaded earlier. Who deletes files or forgets them holds the lock of
the run, see run_lock.py.
"""

import os
from collections.abc import Iterable

from moodle_dl import old_files
from moodle_dl.core.session import Session
from moodle_dl.moodle.mods import belongs_to_a_switched_off_option
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.old_files import DeletionResult
from moodle_dl.types import Course, File


def load_missing_files(session: Session) -> list[Course]:
    """
    The current files that are not on the disk, without those of courses and kinds that are switched off, because no
    scan would find them again.
    """
    courses = MoodleService.filter_courses(session.open_database().get_stored_files(), session.config)
    for course in courses:
        course.files = [
            file
            for file in course.files
            if not os.path.exists(file.saved_to) and not belongs_to_a_switched_off_option(session.config, file)
        ]
    return [course for course in courses if course.files]


def forget_files(session: Session, files: Iterable[File]) -> None:
    """
    Removes their entries, and nothing from the disk. The next scan finds them like new files. Only a full sync brings
    back a single attachment of a forum post or an old calendar event, because a normal one asks only for new ones.
    """
    session.open_database().batch_delete_files_from_db(_check_entries(files))


def load_old_files(session: Session) -> list[Course]:
    "The copies that a newer version has replaced"
    return session.open_database().get_old_files()


def delete_old_files(session: Session, files: Iterable[File]) -> DeletionResult:
    """
    Deletes them from the disk, and their entries. A file that is current by now stays.
    @param files: From load_old_files()
    """
    return old_files.delete_old_files(session.open_database(), _check_entries(files))


def _check_entries(files: Iterable[File]) -> list[File]:
    files = list(files)
    if not all(isinstance(file, File) and file.file_id is not None for file in files):
        raise ValueError('files must be entries of the database')
    return files
