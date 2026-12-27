"""Deletes replaced versions of files that the student no longer wants."""

import logging
import os

from moodle_dl.database import StateRecorder
from moodle_dl.path_identity import PathsInUse
from moodle_dl.types import File


def delete_old_files(database: StateRecorder, files: list[File]) -> tuple[int, int]:
    """
    Delete the files and their entries. A file that a current entry names stays, and so does the entry of a file that
    can not be deleted.
    @param files: From StateRecorder.get_old_files()
    @return: The number of deleted files and of deleted entries
    """
    # A sync can have changed the entries since the files were listed.
    paths_in_use = PathsInUse(entry.saved_to for entry in database.get_current_entries())
    deleted_files = 0
    settled_files = []
    for file in files:
        if paths_in_use.contain(file.saved_to):
            logging.warning('%r was not deleted, because it is the current version of a file', file.saved_to)
            continue
        if os.path.exists(file.saved_to):
            try:
                os.remove(file.saved_to)
            except OSError as err:
                logging.warning('Failed to delete %r: %s', file.saved_to, err)
                continue
            deleted_files += 1
        settled_files.append(file)
    database.batch_delete_files_from_db(settled_files)
    return deleted_files, len(settled_files)
