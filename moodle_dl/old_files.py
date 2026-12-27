"""Deletes replaced versions of files that the student no longer wants."""

import logging
import os
from typing import NamedTuple

from moodle_dl.database import StateRecorder
from moodle_dl.path_identity import PathsInUse
from moodle_dl.types import File


class DeletionResult(NamedTuple):
    deleted_files: int
    deleted_entries: int
    # The log has the reason for each of them.
    kept_files: int


def delete_old_files(database: StateRecorder, files: list[File]) -> DeletionResult:
    """
    Delete the files and their entries. A file that a current entry names stays, and so does the entry of each file that
    was not deleted.
    @param files: From StateRecorder.get_old_files()
    """
    # A sync can have changed the entries since the files were listed.
    paths_in_use = PathsInUse(entry.saved_to for entry in database.get_current_entries())
    deleted_files = 0
    settled_files = []
    for file in files:
        if paths_in_use.contain(file.saved_to):
            logging.warning('%r was not deleted, because it can be the current version of a file', file.saved_to)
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
