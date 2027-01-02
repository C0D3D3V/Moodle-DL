"Copies of moodle_state.db beside it, which the program never deletes, so that the user can go back to them."

import contextlib
import filecmp
import logging
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

from moodle_dl.private_file import copy_rights
from moodle_dl.sqlite_transaction import error_code


@contextlib.contextmanager
def copy_before_change(connection: sqlite3.Connection, db_file: str, reason: str) -> Iterator[Path]:
    """
    Commits at the end of the block. The caller has begun the transaction with BEGIN IMMEDIATE and has not written yet,
    so the copy is what the change starts from, and only one program at a time makes one.
    A new copy goes again if the change has failed for sure, so that not each try leaves one more. Else it stays, and
    the next try finds the same content and uses it.
    @param reason: Becomes a part of the name of the copy. A number follows if the name is taken.
    @raise sqlite3.Error: Nothing was changed, except perhaps after an I/O error in the commit.
    @raise OSError: No copy can be made, and nothing was changed.
    """
    copy, is_new = _save_copy(Path(db_file), reason)
    # Not after the change, because Ctrl+C can end the program before that.
    logging.info('A copy of the database is in %s', copy)
    try:
        yield copy
    except BaseException:
        if is_new:
            _remove_if_possible(copy)
        raise
    try:
        connection.commit()
    except sqlite3.Error as error:
        # These come before the change counts. Ctrl+C is raised only after a commit that has worked.
        if is_new and error_code(error) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_FULL):
            _remove_if_possible(copy)
        raise


def _save_copy(path: Path, reason: str) -> tuple[Path, bool]:
    "@return: The copy, and whether it is new. An earlier try can have left the same one."
    # Under its name there is only a complete copy, also if the program is killed.
    unfinished = path.with_name(f'{path.stem}.copy.tmp')
    try:
        _write_copy(path, unfinished)
        name = f'{path.stem}.{reason}'
        copy, number = path.with_name(f'{name}{path.suffix}'), 1
        while os.path.lexists(copy):
            if _is_same_copy(unfinished, copy, path):
                _remove_if_possible(unfinished)
                return copy, False
            number += 1
            copy = path.with_name(f'{name}_{number}{path.suffix}')
        os.rename(unfinished, copy)
    except BaseException:
        _remove_if_possible(unfinished)
        # SQLite leaves it on a full disk.
        _remove_if_possible(path.with_name(f'{unfinished.name}-journal'))
        raise
    return copy, True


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
    try:
        copy_rights(path, target_path)
    except OSError as error:
        logging.warning(
            'The copy of the database can not get the same rights as the database, so perhaps only you can read it: %s',
            error,
        )


def _is_same_copy(file: Path, copy: Path, database: Path) -> bool:
    try:
        if os.path.samefile(copy, database):
            return False
        # It remembers results by the time of a file, and some drives only know even seconds.
        filecmp.clear_cache()
        return filecmp.cmp(file, copy, shallow=False)
    except OSError:
        return False


def _remove_if_possible(file: Path) -> None:
    "A file that stays does no harm. On Windows another program can have it open."
    with contextlib.suppress(OSError):
        file.unlink(missing_ok=True)
