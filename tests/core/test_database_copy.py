"Before an update changes a database with entries, a copy of it is saved that an older release can open."

import logging
import os
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from moodle_dl import database_copy, database_schema
from moodle_dl.database_schema import CURRENT_VERSION, STEPS, bring_up_to_date
from moodle_dl.failures import RunFailureKind, classify_failed_run, find_folder_of_problem
from moodle_dl.version import __version__
from tests.old_databases import OLDER_VERSIONS, load_old_database
from tests.waiting import LIMIT_SECONDS

NAME = f'moodle_state.before_update_to_{__version__}'

needs_rights = pytest.mark.skipif(
    sys.platform == 'win32' or os.geteuid() == 0, reason='Windows has no such rights, and root may do everything'
)


@pytest.fixture
def database(tmp_path) -> Path:
    return tmp_path / 'moodle_state.db'


def dump(path: Path) -> tuple[int, list[str]]:
    "@return: The version, and everything that is in the database"
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute('PRAGMA user_version;').fetchone()[0], list(connection.iterdump())


def execute(path: Path, statement: str) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(statement)


def files_beside(database: Path) -> list[str]:
    return sorted(path.name for path in database.parent.iterdir() if path != database)


def add_invented_column(cursor: sqlite3.Cursor) -> None:
    database_schema._add_column(cursor, 'invented', "text DEFAULT '' NOT NULL")


def use_steps(monkeypatch, *steps) -> None:
    monkeypatch.setattr(database_schema, 'STEPS', steps)
    monkeypatch.setattr(database_schema, 'CURRENT_VERSION', len(steps))


@pytest.fixture
def next_version(monkeypatch):
    "All that a developer does for a new version is one more step."
    database_schema._columns_of_version.cache_clear()
    use_steps(monkeypatch, *STEPS, add_invented_column)
    yield
    database_schema._columns_of_version.cache_clear()


@pytest.mark.parametrize('version', OLDER_VERSIONS)
def test_the_copy_is_the_database_from_before(database, caplog, version):
    load_old_database(database, version)
    before = dump(database)

    with caplog.at_level(logging.INFO):
        bring_up_to_date(str(database))

    assert files_beside(database) == [f'{NAME}.db']
    assert dump(database.with_name(f'{NAME}.db')) == before
    assert dump(database)[0] == CURRENT_VERSION
    assert str(database.with_name(f'{NAME}.db')) in caplog.text


def test_a_new_step_gets_its_copy_by_itself(database, next_version, monkeypatch):
    with monkeypatch.context() as patch:
        use_steps(patch, *STEPS)
        load_old_database(database, OLDER_VERSIONS[-1])
        bring_up_to_date(str(database))
    first_copy = database.with_name(f'{NAME}.db')
    content = first_copy.read_bytes()
    before = dump(database)

    bring_up_to_date(str(database))

    assert files_beside(database) == [f'{NAME}.db', f'{NAME}_2.db']
    assert first_copy.read_bytes() == content
    assert dump(database.with_name(f'{NAME}_2.db')) == before
    assert before[0] == CURRENT_VERSION
    assert dump(database)[0] == CURRENT_VERSION + 1
    assert 'invented' in '\n'.join(dump(database)[1])


@pytest.mark.parametrize('version', [None, *OLDER_VERSIONS])
def test_a_database_without_entries_gets_no_copy(database, version):
    if version is not None:
        load_old_database(database, version, 'DELETE FROM files;')

    for _ in range(2):
        bring_up_to_date(str(database))

    assert files_beside(database) == []


def test_a_current_or_newer_database_gets_no_copy(database):
    load_old_database(database, 5)
    bring_up_to_date(str(database))
    database.with_name(f'{NAME}.db').unlink()

    for version in (CURRENT_VERSION, CURRENT_VERSION + 1):
        execute(database, f'PRAGMA user_version = {version};')
        bring_up_to_date(str(database))

    assert files_beside(database) == []


def test_entries_of_any_table_count(database):
    load_old_database(
        database,
        5,
        'DELETE FROM files;',
        'CREATE TABLE "other ""things""" (a);',
        'INSERT INTO "other ""things""" VALUES (1);',
    )

    bring_up_to_date(str(database))

    assert files_beside(database) == [f'{NAME}.db']


def fail_with(error: OSError):
    def fail(*_):
        raise error

    return fail


@pytest.mark.parametrize('name', ['open', 'rename'])
@pytest.mark.parametrize(
    ('error', 'kind'),
    [
        (OSError(28, 'No space left on device', 'PATH'), RunFailureKind.DISK_FULL),
        (PermissionError(13, 'Permission denied', 'PATH'), RunFailureKind.NOT_WRITABLE),
    ],
)
def test_without_a_copy_nothing_is_updated(database, monkeypatch, name, error, kind):
    load_old_database(database, 5)
    content = database.read_bytes()
    error.filename = str(database.with_name('moodle_state.copy.tmp'))

    with monkeypatch.context() as patch:
        patch.setattr(os, name, fail_with(error))
        with pytest.raises(RuntimeError) as caught:
            bring_up_to_date(str(database))

    message = str(caught.value)
    assert message.startswith(f'Could not update the database from version 5 to {CURRENT_VERSION}, because no copy')
    assert error.strerror in message
    assert 'Nothing was changed.' in message
    assert 'free space' in message
    assert classify_failed_run(caught.value) is kind
    assert find_folder_of_problem(caught.value, 'downloads', 'other') == str(database.parent)
    assert database.read_bytes() == content
    assert files_beside(database) == []


@needs_rights
def test_a_folder_without_the_right_to_write_is_named(database):
    load_old_database(database, 5)
    content = database.read_bytes()
    database.parent.chmod(0o500)
    try:
        with pytest.raises(RuntimeError, match='no copy of it can be made before: .*Permission denied') as caught:
            bring_up_to_date(str(database))
    finally:
        database.parent.chmod(0o700)

    assert classify_failed_run(caught.value) is RunFailureKind.NOT_WRITABLE
    assert database.read_bytes() == content


def test_an_update_that_fails_each_time_leaves_no_copies(database, monkeypatch, next_version):
    load_old_database(database, 5)
    content = database.read_bytes()
    database_schema._columns_of_version(CURRENT_VERSION + 1)

    def fail_in_the_middle(cursor):
        cursor.execute('DELETE FROM files;')
        raise sqlite3.OperationalError('a mistake')

    use_steps(monkeypatch, *STEPS, fail_in_the_middle)

    for _ in range(3):
        with pytest.raises(RuntimeError, match='a mistake'):
            bring_up_to_date(str(database))

    assert database.read_bytes() == content
    assert files_beside(database) == []


# Ends like a crash, so nothing is cleaned up.
PROGRAM_THAT_IS_KILLED = """
import os, sqlite3, sys
from moodle_dl import database_schema
def die(*_):
    os._exit(7)
def die_after(function):
    return lambda *args: (function(*args), die())
if sys.argv[2] == 'before the copy has its name':
    os.rename = die
elif sys.argv[2] == 'after the copy':
    database_schema.copy_database = die_after(database_schema.copy_database)
else:
    database_schema._complete = die_after(database_schema._complete)
database_schema.bring_up_to_date(sys.argv[1])
"""


@pytest.mark.parametrize(
    ('moment', 'left_behind'),
    [
        ('before the copy has its name', 'moodle_state.copy.tmp'),
        ('after the copy', f'{NAME}.db'),
        ('before the commit', f'{NAME}.db'),
    ],
)
def test_after_a_killed_update_there_is_one_complete_copy(database, moment, left_behind):
    load_old_database(database, 3)
    before = dump(database)
    for _ in range(2):
        command = [sys.executable, '-c', PROGRAM_THAT_IS_KILLED, str(database), moment]
        assert subprocess.run(command, check=False, timeout=LIMIT_SECONDS).returncode == 7
        # What a cut off transaction leaves belongs to the database.
        assert [name for name in files_beside(database) if name != 'moodle_state.db-journal'] == [left_behind]

    bring_up_to_date(str(database))

    assert files_beside(database) == [f'{NAME}.db']
    assert dump(database.with_name(f'{NAME}.db')) == before
    assert dump(database)[0] == CURRENT_VERSION


def test_an_unfinished_copy_is_no_obstacle(database):
    load_old_database(database, 5)
    before = dump(database)
    database.with_name('moodle_state.copy.tmp').write_bytes(b'half' * 5000)

    bring_up_to_date(str(database))

    assert files_beside(database) == [f'{NAME}.db']
    assert dump(database.with_name(f'{NAME}.db')) == before


PROGRAM_THAT_WRITES = """
import sqlite3, sys
try:
    sqlite3.connect(sys.argv[1], timeout=0).execute('BEGIN IMMEDIATE;')
except sqlite3.OperationalError as error:
    print(error)
"""


def test_no_other_program_can_write_between_the_copy_and_the_update(database, monkeypatch):
    load_old_database(database, 5)
    answers = []

    def copy_and_look(*args):
        copy = database_copy.copy_database(*args)
        command = [sys.executable, '-c', PROGRAM_THAT_WRITES, str(database)]
        result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=LIMIT_SECONDS)
        answers.append(result.stdout.strip())
        return copy

    monkeypatch.setattr(database_schema, 'copy_database', copy_and_look)
    bring_up_to_date(str(database))

    assert answers == ['database is locked']


@needs_rights
@pytest.mark.parametrize('rights', [0o600, 0o640, 0o664])
def test_the_copy_has_the_rights_of_the_database_and_is_private_before(database, monkeypatch, rights):
    load_old_database(database, 5)
    database.chmod(rights)
    rights_before = []
    copy_rights = database_copy.copy_rights

    def look_and_copy_rights(source, target):
        rights_before.append(stat.S_IMODE(target.stat().st_mode))
        copy_rights(source, target)

    monkeypatch.setattr(database_copy, 'copy_rights', look_and_copy_rights)
    bring_up_to_date(str(database))

    assert rights_before == [0o600]
    assert stat.S_IMODE(database.with_name(f'{NAME}.db').stat().st_mode) == rights


@needs_rights
def test_a_copy_that_can_not_get_the_rights_stays_private(database, monkeypatch):
    load_old_database(database, 5)
    database.chmod(0o664)
    monkeypatch.setattr(database_copy, 'copy_rights', fail_with(PermissionError(1, 'Operation not permitted')))

    bring_up_to_date(str(database))

    assert stat.S_IMODE(database.with_name(f'{NAME}.db').stat().st_mode) == 0o600
