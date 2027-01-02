"Copies of moodle_state.db beside it, which the program never deletes, so that the user can go back to them."

import contextlib
import filecmp
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from moodle_dl.private_file import copy_rights


@dataclass(frozen=True)
class DatabaseCopy:
    path: Path
    is_new: bool

    def remove_if_new(self) -> None:
        "For a change that failed, so that each try does not leave one more copy. It hides no error before it."
        if self.is_new:
            _remove_if_possible(self.path)


def copy_database(db_file: str, reason: str) -> DatabaseCopy:
    """
    The caller has begun a transaction with BEGIN IMMEDIATE and has not written yet, so the copy is what the change
    starts from, and only one program at a time makes one.
    @param reason: Becomes a part of the name. A number follows if the name is taken.
    @return: The copy of an earlier try, if that was killed before it changed anything
    @raise sqlite3.Error: There is no new copy. The same for an OSError.
    """
    path = Path(db_file)
    # Under its name there is only a complete copy, also if the program is killed.
    unfinished = path.with_name(f'{path.stem}.copy.tmp')
    try:
        _write_copy(path, unfinished)
        name = f'{path.stem}.{reason}'
        copy, number = path.with_name(f'{name}{path.suffix}'), 1
        while os.path.lexists(copy):
            if _have_same_content(unfinished, copy):
                unfinished.unlink()
                return DatabaseCopy(copy, is_new=False)
            number += 1
            copy = path.with_name(f'{name}_{number}{path.suffix}')
        os.rename(unfinished, copy)
    except BaseException:
        _remove_if_possible(unfinished)
        raise
    return DatabaseCopy(copy, is_new=True)


def _write_copy(path: Path, target_path: Path) -> None:
    target_path.unlink(missing_ok=True)
    # It holds private texts, so nobody else may read it, not even while it is written.
    os.close(os.open(target_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    # Never open the database itself as a file: closing it would end the locks that SQLite holds for this process.
    with (
        contextlib.closing(sqlite3.connect(str(path))) as source,
        contextlib.closing(sqlite3.connect(str(target_path))) as target,
    ):
        source.backup(target)
    # Not every file system knows rights or other owners. Then the copy stays private.
    with contextlib.suppress(OSError):
        copy_rights(path, target_path)


def _have_same_content(file: Path, other: Path) -> bool:
    try:
        return filecmp.cmp(file, other, shallow=False)
    except OSError:
        return False


def _remove_if_possible(file: Path) -> None:
    "After an error that is more important. On Windows another program can have the file open."
    with contextlib.suppress(OSError):
        file.unlink(missing_ok=True)
