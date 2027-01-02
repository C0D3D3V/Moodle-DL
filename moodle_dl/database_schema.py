"The tables of moodle_state.db, and the steps that bring an older database to the current version."

import logging
import sqlite3
from functools import cache

from moodle_dl.database_copy import copy_before_change
from moodle_dl.sqlite_transaction import error_code, transaction
from moodle_dl.version import ISSUES_URL, __version__

_INDEXES = {'idx_module_id': 'module_id', 'idx_course_id': 'course_id'}

# Since then, a table "old_files" is none of ours.
_FIRST_VERSION_WITH_FILE_ID = 4

_HOW_TO_REPORT = f'Please keep this file and report the problem at {ISSUES_URL}.'

_TABLES_FOR_LINKS = {
    # Relative addresses in saved documents lead to the old path until LocalLinks has updated them.
    'moves_with_outdated_links': """
        move_id INTEGER PRIMARY KEY AUTOINCREMENT,
        old_path text NOT NULL,
        new_path text NOT NULL
        """,
    # A document can be updated before a move is forgotten, when a run is interrupted or another one fails.
    'documents_with_updated_links': """
        saved_to text PRIMARY KEY,
        move_id integer NOT NULL
        """,
}


class UnsuitableDatabaseError(sqlite3.DatabaseError):
    "Its entries could get lost, so it stays as it is."


def bring_up_to_date(db_file: str) -> None:
    """
    Creates the database if there is none. Writes nothing if all is there, so it also works in a read only folder and
    beside a program that writes. If there are entries, a copy of the database is saved before.
    @raise RuntimeError: The database stays as it was, except perhaps after an I/O error in the commit.
        Its cause is the sqlite3.Error, or the OSError of the copy.
    """
    task = 'open the database'
    try:
        with transaction(db_file) as cursor:
            _refuse_if_too_new(cursor)
            if _is_complete(cursor):
                return
            task = _name_task(cursor)
            # A plain BEGIN fails at once if another program writes, instead of waiting for it.
            cursor.execute('BEGIN IMMEDIATE;')
            # Another program can have done the work in the meantime.
            _refuse_if_too_new(cursor)
            if not _is_complete(cursor):
                if _has_entries(cursor):
                    _complete_after_copy(cursor, db_file, task)
                else:
                    _complete(cursor)
    except UnsuitableDatabaseError as error:
        raise RuntimeError(f'Could not {task}: {error} Nothing was changed.') from error
    except sqlite3.Error as error:
        is_in_use = error_code(error) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
        reason = ', because another program is using it' if is_in_use else ''
        raise RuntimeError(f'Could not {task}{reason}: {error}') from error


def _complete_after_copy(cursor: sqlite3.Cursor, db_file: str, task: str) -> None:
    _refuse_if_unsuitable(cursor)
    logging.info('The database gets a new structure. Before that, a copy of it is saved.')
    is_copied = False
    try:
        with copy_before_change(cursor.connection, db_file, f'before_update_to_{__version__}'):
            is_copied = True
            _complete(cursor)
    except (OSError, sqlite3.Error) as error:
        if is_copied:
            raise
        raise RuntimeError(
            f'Could not {task}, because no copy of it can be made before: {error}. Nothing was changed.'
            ' Usually the disk is full, or Moodle-DL may not write into the folder of the database.'
        ) from error
    logging.info('The database has its new structure.')


def _refuse_if_unsuitable(cursor: sqlite3.Cursor) -> None:
    "Only reads. With a table old_files, or without files, _complete() has to write before it can tell."
    if _load_columns(cursor, 'files') and not _load_columns(cursor, 'old_files'):
        _find_version_of_files(cursor)


def _has_entries(cursor: sqlite3.Cursor) -> bool:
    "In any table, also one that is created on first use"
    # A virtual table has no page of its own. Without the program that made it, it can not be read.
    cursor.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND rootpage > 0 AND name NOT LIKE 'sqlite!_%' ESCAPE '!';"
    )
    return any(_has_rows(cursor, '"{}"'.format(name.replace('"', '""'))) for (name,) in cursor.fetchall())


def _refuse_if_too_new(cursor: sqlite3.Cursor) -> None:
    version = _load_version(cursor)
    if version > CURRENT_VERSION and not _has_all_tables(cursor):
        raise UnsuitableDatabaseError(
            f'A newer Moodle-DL made it (version {version}), and this one only knows version {CURRENT_VERSION}.'
            ' Please update Moodle-DL.'
        )


def _is_complete(cursor: sqlite3.Cursor) -> bool:
    version = _load_version(cursor)
    if version != CURRENT_VERSION:
        # Nothing is added to a newer one, not even an index.
        return version > CURRENT_VERSION
    return (
        _has_all_tables(cursor)
        and _load_names(cursor, 'index') >= _INDEXES.keys()
        and not _is_old_files_the_real_table(cursor)
    )


def _has_all_tables(cursor: sqlite3.Cursor) -> bool:
    return all(
        columns <= _load_columns(cursor, table) for table, columns in _columns_of_version(CURRENT_VERSION).items()
    )


def _name_task(cursor: sqlite3.Cursor) -> str:
    version = _load_version(cursor)
    if version == 0 and not _load_names(cursor, 'table'):
        return 'create the database'
    if version < CURRENT_VERSION:
        return f'update the database from version {version} to {CURRENT_VERSION}'
    return 'complete the database'


def _complete(cursor: sqlite3.Cursor) -> None:
    "Never commit in between: the program can end at any moment."
    _clear_up_old_files(cursor)
    if _load_version(cursor) == 0:
        _create_first_files_table(cursor)
    version = _find_version_of_files(cursor)
    _create_tables_for_links(cursor)
    for step in STEPS[version:]:
        step(cursor)
    for name, column in _INDEXES.items():
        cursor.execute(f'CREATE INDEX IF NOT EXISTS {name} ON files ({column});')
    cursor.execute(f'PRAGMA user_version = {CURRENT_VERSION};')
    if not _is_complete(cursor):
        raise UnsuitableDatabaseError(f'Some of its tables or columns are missing. {_HOW_TO_REPORT}')
    logging.debug('The database was brought from version %d to %d', version, CURRENT_VERSION)


def _clear_up_old_files(cursor: sqlite3.Cursor) -> None:
    "Up to 2.3.13, a program that ended within the step to version 4 could leave this table behind."
    if _is_old_files_the_real_table(cursor):
        _bring_back_old_files(cursor)
        return
    is_copy_made_by_hand = (
        'file_id' in _load_columns(cursor, 'files')
        and _has_rows(cursor, 'files')
        and not _has_our_index(cursor, 'old_files')
    )
    is_before_file_id = _load_version(cursor) in range(_FIRST_VERSION_WITH_FILE_ID)
    if is_before_file_id and not is_copy_made_by_hand and _load_columns(cursor, 'old_files'):
        if _has_rows(cursor, 'old_files'):
            raise UnsuitableDatabaseError(
                f'The table "old_files" has entries too, and it is not clear which ones count. {_HOW_TO_REPORT}'
            )
        cursor.execute('DROP TABLE old_files;')


def _is_old_files_the_real_table(cursor: sqlite3.Cursor) -> bool:
    """
    Also if both are empty: then it is a new database that was cut off.
    A table with the key file_id can be a copy made by hand, or one that a second 2.3.13 has renamed before it had an
    index. Entries that a release left behind count more than such a copy.
    """
    return (
        _load_columns(cursor, 'old_files') >= _columns_of_version(_FIRST_VERSION_WITH_FILE_ID - 1)['files']
        and (_has_our_index(cursor, 'old_files') or _is_primary_key(cursor, 'old_files', 'file_id'))
        and not (_load_columns(cursor, 'files') and _has_rows(cursor, 'files'))
    )


def _bring_back_old_files(cursor: sqlite3.Cursor) -> None:
    cursor.execute('DROP TABLE IF EXISTS files;')
    cursor.execute('ALTER TABLE old_files RENAME TO files;')
    cursor.execute(f'PRAGMA user_version = {_FIRST_VERSION_WITH_FILE_ID - 1};')


def _has_our_index(cursor: sqlite3.Cursor, table: str) -> bool:
    """
    A renamed table keeps its index. A copy made by hand can not have it, because the name is taken. But a table of ours
    can lack it: up to 2.3.13, the step to version 4 left the new table without one until the next start.
    """
    return any(name.lower() == 'idx_module_id' for _, name, *_ in cursor.execute(f'PRAGMA index_list({table});'))


def _find_version_of_files(cursor: sqlite3.Cursor) -> int:
    """
    The number in the database can be wrong: a copy made with .dump has 0, and a 2.3.13 that runs at the same time can
    write a lower one over ours. Without file_id only the number tells what "modified" means, and the columns may be
    those of the next version, if 2.3.13 ended within a step.
    @return: Where the steps begin. Never later than the number says, because not every step adds a column to files, but
        at least the first version with a file_id if there is one.
    """
    number = _load_version(cursor)
    columns = _load_columns(cursor, 'files')
    if 'file_id' in columns and (number >= _FIRST_VERSION_WITH_FILE_ID or _is_primary_key(cursor, 'files', 'file_id')):
        for version in range(CURRENT_VERSION, _FIRST_VERSION_WITH_FILE_ID - 1, -1):
            if columns >= _columns_of_version(version)['files']:
                return max(_FIRST_VERSION_WITH_FILE_ID, min(number, version))
    elif number in range(_FIRST_VERSION_WITH_FILE_ID):
        next_number = min(number + 1, _FIRST_VERSION_WITH_FILE_ID - 1)
        if _columns_of_version(number)['files'] <= columns <= _columns_of_version(next_number)['files']:
            return number
    raise UnsuitableDatabaseError(f'Its tables are not those of version {number}. {_HOW_TO_REPORT}')


@cache
def _columns_of_version(version: int) -> dict[str, frozenset[str]]:
    "@return: For each table. The tables for links have no version of their own."
    with transaction(':memory:') as cursor:
        _create_first_files_table(cursor)
        _create_tables_for_links(cursor)
        for step in STEPS[:version]:
            step(cursor)
        return {table: _load_columns(cursor, table) for table in _load_names(cursor, 'table')}


def _load_version(cursor: sqlite3.Cursor) -> int:
    return cursor.execute('PRAGMA user_version;').fetchone()[0]


# SQLite takes names in upper and lower case as the same, so they are compared in lower case.


def _load_names(cursor: sqlite3.Cursor, kind: str) -> set[str]:
    """
    @param kind: table or index
    @return: Without those that SQLite makes for itself
    """
    statement = "SELECT lower(name) FROM sqlite_master WHERE type = ? AND name NOT LIKE 'sqlite!_%' ESCAPE '!';"
    return {name for (name,) in cursor.execute(statement, (kind,)).fetchall()}


def _load_columns(cursor: sqlite3.Cursor, table: str) -> frozenset[str]:
    "@return: Empty if there is no such table"
    return frozenset(name.lower() for _, name, *_ in cursor.execute(f'PRAGMA table_info({table});').fetchall())


def _is_primary_key(cursor: sqlite3.Cursor, table: str, column: str) -> bool:
    rows = cursor.execute(f'PRAGMA table_info({table});').fetchall()
    return any(name.lower() == column and place_in_key for _, name, *_, place_in_key in rows)


def _has_rows(cursor: sqlite3.Cursor, table: str) -> bool:
    return cursor.execute(f'SELECT EXISTS (SELECT 1 FROM {table});').fetchone() == (1,)


def _create_tables_for_links(cursor: sqlite3.Cursor) -> None:
    for name, columns in _TABLES_FOR_LINKS.items():
        cursor.execute(f'CREATE TABLE IF NOT EXISTS {name} ({columns});')


def _create_first_files_table(cursor: sqlite3.Cursor) -> None:
    cursor.execute(
        """CREATE TABLE IF NOT EXISTS files (
        course_id integer NOT NULL,
        course_fullname integer NOT NULL,
        module_id integer NOT NULL,
        section_name text NOT NULL,
        module_name text NOT NULL,
        content_filepath text NOT NULL,
        content_filename text NOT NULL,
        content_fileurl text NOT NULL,
        content_filesize integer NOT NULL,
        content_timemodified integer NOT NULL,
        module_modname text NOT NULL,
        content_type text NOT NULL,
        content_isexternalfile text NOT NULL,
        saved_to text NOT NULL,
        time_stamp integer NOT NULL,
        modified integer DEFAULT 0 NOT NULL,
        deleted integer DEFAULT 0 NOT NULL,
        notified integer DEFAULT 0 NOT NULL
        );"""
    )


def _add_column(cursor: sqlite3.Cursor, name: str, declaration: str) -> None:
    if name not in _load_columns(cursor, 'files'):
        cursor.execute(f'ALTER TABLE files ADD COLUMN {name} {declaration};')


def _add_hash(cursor: sqlite3.Cursor) -> None:
    _add_column(cursor, 'hash', 'text NULL')


def _add_moved(cursor: sqlite3.Cursor) -> None:
    _add_column(cursor, 'moved', 'integer DEFAULT 0 NOT NULL')


def _forget_modified(cursor: sqlite3.Cursor) -> None:
    "Before version 3 it stood at the current entry of a changed file, since then at the one that was replaced."
    cursor.execute('UPDATE files SET modified = 0 WHERE modified = 1;')


def _add_file_id(cursor: sqlite3.Cursor) -> None:
    "SQLite can not add a primary key to a table, so all entries go into a new one."
    cursor.execute('ALTER TABLE files RENAME TO old_files;')
    cursor.execute(
        """CREATE TABLE files (
        file_id INTEGER PRIMARY KEY AUTOINCREMENT,
        course_id integer NOT NULL,
        course_fullname integer NOT NULL,
        module_id integer NOT NULL,
        section_name text NOT NULL,
        module_name text NOT NULL,
        content_filepath text NOT NULL,
        content_filename text NOT NULL,
        content_fileurl text NOT NULL,
        content_filesize integer NOT NULL,
        content_timemodified integer NOT NULL,
        module_modname text NOT NULL,
        content_type text NOT NULL,
        content_isexternalfile text NOT NULL,
        saved_to text NOT NULL,
        hash text NULL,
        time_stamp integer NOT NULL,
        old_file_id integer NULL,
        modified integer DEFAULT 0 NOT NULL,
        moved integer DEFAULT 0 NOT NULL,
        deleted integer DEFAULT 0 NOT NULL,
        notified integer DEFAULT 0 NOT NULL
        );"""
    )
    names = ', '.join(_load_columns(cursor, 'old_files'))
    cursor.execute(f'INSERT INTO files ({names}) SELECT {names} FROM old_files ORDER BY rowid;')
    cursor.execute('DROP TABLE old_files;')


def _add_section_id(cursor: sqlite3.Cursor) -> None:
    _add_column(cursor, 'section_id', 'integer DEFAULT 0 NOT NULL')


def _add_parent_section_name(cursor: sqlite3.Cursor) -> None:
    _add_column(cursor, 'parent_section_name', "text DEFAULT '' NOT NULL")


# The place of a step is the version that it starts from. Rules for a new step:
# 1. It may add a table, or a column with a default, because an older Moodle-DL saves files without it. It may change
#    values if an older Moodle-DL still reads them right.
# 2. It must not remove or rename a table or a column, or give one another meaning, because an older Moodle-DL goes on
#    with a newer database if all that it knows is there.
# 3. It can run again, because the number in the database can be too low. So it only adds what is missing (_add_column,
#    CREATE TABLE IF NOT EXISTS), and values that it has changed before, or that were saved since, stay as they are.
STEPS = (
    _add_hash,
    _add_moved,
    _forget_modified,
    _add_file_id,
    _add_section_id,
    _add_parent_section_name,
)
CURRENT_VERSION = len(STEPS)
