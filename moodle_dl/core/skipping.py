"""
Files of a scan that the user does not want: only this time, or always. Moodle lists some files only once, like those of
forum posts, so they are noted before they are skipped. Otherwise no later scan would offer them again.
"""

from collections.abc import Collection

from moodle_dl.core.session import Session
from moodle_dl.core.sync import SyncPlan
from moodle_dl.moodle.always_skip import (
    always_skip_key,
    always_skip_key_without_type,
    find_always_skipped_files,
)
from moodle_dl.moodle.pending_files import note_files_listed_only_once
from moodle_dl.types import Course, File

__all__ = ['always_skip', 'find_always_skipped_files', 'identify', 'skip_this_time', 'stop_skipping']

ListedFile = tuple[Course, File]


def identify(course: Course, file: File) -> str:
    "@return: The same text for the same file in each scan"
    return always_skip_key(course.id, file)


def skip_this_time(plan: SyncPlan, files: Collection[ListedFile]) -> None:
    """
    The next scan finds them again. The caller leaves them out of the plan that download() gets.
    @raise sqlite3.Error: They could not be noted, so they must not be skipped
    """
    _note_for_later_scans(plan, files)


def always_skip(session: Session, plan: SyncPlan, files: Collection[ListedFile]) -> None:
    """
    No sync downloads them until stop_skipping(). The caller leaves them out of the plan that download() gets.
    @raise sqlite3.Error: They could not be noted, and nothing was changed
    @raise OSError: config.json could not be written, so they are not skipped
    """
    _note_for_later_scans(plan, files)
    with session.config.in_one_write():
        entries = set(session.config.get_always_skip_files())
        entries.update(identify(course, file) for course, file in files)
        session.config.set_property('always_skip_files', sorted(entries))


def stop_skipping(session: Session, files: Collection[ListedFile]) -> None:
    "@raise OSError: config.json could not be written, so they are still skipped"
    _check(files)
    with session.config.in_one_write():
        entries = set(session.config.get_always_skip_files())
        for course, file in files:
            entry = identify(course, file)
            # An older entry without a type can belong to another file with the same name, so it goes only if the file
            # has no entry of its own.
            entries.discard(entry if entry in entries else always_skip_key_without_type(course.id, file))
        session.config.set_property('always_skip_files', sorted(entries))


def _note_for_later_scans(plan: SyncPlan, files: Collection[ListedFile]) -> None:
    _check(files)
    note_files_listed_only_once(((course.id, file) for course, file in files), plan.database)


def _check(files: Collection[ListedFile]) -> None:
    if not all(isinstance(course, Course) and isinstance(file, File) for course, file in files):
        raise ValueError('files must be pairs of a Course and a File')
