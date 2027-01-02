"""A new database, and one of an older version: an end in the middle of the work on it, and other programs beside it."""

import sqlite3
import sys
import threading
from contextlib import closing

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.database_schema import CURRENT_VERSION
from tests.conftest import load_configured, run_cli
from tests.old_databases import OLDER_VERSIONS, load_old_database
from tests.waiting import LIMIT_SECONDS

# In every version. Each value is another one, so that no column can take the place of another.
ROW = {
    'course_id': 1,
    'course_fullname': 'Analysis "I"',
    'module_id': 2,
    'section_name': 'Übung',
    'module_name': 'Sheet',
    'content_filepath': '/',
    'content_filename': 'sheet.pdf',
    'content_fileurl': 'https://moodle.example.org/sheet.pdf',
    'content_filesize': 3,
    'content_timemodified': 4,
    'module_modname': 'resource',
    'content_type': 'file',
    'content_isexternalfile': '0',
    'saved_to': '/courses/sheet.pdf',
    'time_stamp': 5,
    'modified': 0,
    'deleted': 6,
    'notified': 7,
}


class _Ended(Exception):
    pass


def cursor_that_ends(is_last):
    "@param is_last: Is asked after each statement"

    class Cursor(sqlite3.Cursor):
        def execute(self, statement, *args):
            result = super().execute(statement, *args)
            if is_last(statement):
                raise _Ended
            return result

    return Cursor


def open_and_end_after(statements: int | None, monkeypatch, config, opts) -> int:
    """
    What is not committed by then is lost, like at the end of the process.
    @param statements: None to go on to the end
    @return: How many statements were run
    """
    count = 0
    connect = sqlite3.connect

    def is_last(_statement) -> bool:
        nonlocal count
        count += 1
        return count == statements

    class Connection(sqlite3.Connection):
        def cursor(self):
            return super().cursor(cursor_that_ends(is_last))

    with monkeypatch.context() as patch:
        # What is built in the memory to compare with is no work on the database.
        patch.setattr(
            sqlite3, 'connect', lambda path: connect(path) if path == ':memory:' else connect(path, factory=Connection)
        )
        StateRecorder(config, opts)
    return count


def create_old_database(path, version: int) -> list[dict]:
    "@return: Its rows, as the current version has to show them"
    load_old_database(path, version)
    rows = [ROW, ROW | {'content_filename': "it's new.pdf", 'saved_to': '/courses/new.pdf', 'deleted': 0}]
    if version >= 1:
        rows = [row | {'hash': 'abc'} for row in rows]
    if version >= 2:
        rows = [row | {'moved': 8} for row in rows]
    if version >= 5:
        rows = [row | {'section_id': 9} for row in rows]
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute('DELETE FROM files;')
        for row in rows:
            places = ', '.join(f':{name}' for name in row)
            connection.execute(f'INSERT INTO files ({", ".join(row)}) VALUES ({places});', row)
    return [{'hash': None, 'moved': 0, 'section_id': 0, 'parent_section_name': ''} | row for row in rows]


def load_rows(path, columns) -> tuple[int, list[dict]]:
    "@return: The version of the database, and its rows"
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute(f'SELECT {", ".join(columns)} FROM files ORDER BY file_id;').fetchall()
        return connection.execute('PRAGMA user_version;').fetchone()[0], [
            dict(zip(columns, row, strict=True)) for row in rows
        ]


@pytest.fixture
def configured(fake_moodle, workdir):
    return load_configured(workdir, fake_moodle)


@pytest.fixture
def database(workdir):
    return workdir / 'moodle_state.db'


def test_a_folder_stays_usable_wherever_the_creation_of_its_database_ends(configured, database, monkeypatch):
    all_statements = open_and_end_after(None, monkeypatch, *configured)
    assert all_statements > 10

    for statements in range(1, all_statements + 1):
        database.unlink()
        with pytest.raises(_Ended):
            open_and_end_after(statements, monkeypatch, *configured)

        assert StateRecorder(*configured).get_stored_files() == [], f'ended after statement {statements}'


@pytest.mark.parametrize('version', OLDER_VERSIONS)
def test_no_row_is_lost_wherever_the_update_of_an_older_database_ends(configured, database, monkeypatch, version):
    create_old_database(database, version)
    all_statements = open_and_end_after(None, monkeypatch, *configured)

    for statements in range(1, all_statements + 1):
        database.unlink()
        rows = create_old_database(database, version)
        with pytest.raises(_Ended):
            open_and_end_after(statements, monkeypatch, *configured)

        StateRecorder(*configured)

        assert load_rows(database, list(rows[0])) == (CURRENT_VERSION, rows), f'ended after statement {statements}'


def test_the_update_of_an_older_database_waits_for_a_program_that_writes(configured, database, monkeypatch):
    rows = create_old_database(database, 4)
    connect = sqlite3.connect
    has_to_wait = threading.Event()

    class Connection(sqlite3.Connection):
        def cursor(self):
            return super().cursor(Cursor)

    class Cursor(sqlite3.Cursor):
        def execute(self, statement, *args):
            if statement.startswith('BEGIN'):
                has_to_wait.set()
            return super().execute(statement, *args)

    with closing(connect(database, check_same_thread=False)) as other_program:
        other_program.execute('BEGIN IMMEDIATE;')

        def write_for_a_moment() -> None:
            has_to_wait.wait(LIMIT_SECONDS)
            # Long enough for a try that does not wait to fail
            threading.Event().wait(0.3)
            other_program.rollback()

        writer = threading.Thread(target=write_for_a_moment)
        writer.start()
        try:
            with monkeypatch.context() as patch:
                patch.setattr(sqlite3, 'connect', lambda path: connect(path, timeout=LIMIT_SECONDS, factory=Connection))
                StateRecorder(*configured)
        finally:
            has_to_wait.set()
            writer.join()

    assert load_rows(database, list(rows[0])) == (CURRENT_VERSION, rows)


def test_a_complete_database_opens_beside_a_program_that_writes(configured, database, monkeypatch):
    StateRecorder(*configured)
    connect = sqlite3.connect
    with closing(connect(database)) as other_program, monkeypatch.context() as patch:
        other_program.execute('BEGIN IMMEDIATE;')
        patch.setattr(sqlite3, 'connect', lambda path: connect(path, timeout=0))

        StateRecorder(*configured)


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no read only folders')
def test_a_complete_database_opens_in_a_read_only_folder(configured, database, workdir):
    StateRecorder(*configured)
    database.chmod(0o444)
    workdir.chmod(0o555)
    try:
        assert StateRecorder(*configured).get_stored_files() == []
    finally:
        workdir.chmod(0o755)
        database.chmod(0o644)


@pytest.mark.parametrize(
    ('version', 'change', 'reason'),
    [
        (CURRENT_VERSION + 1, 'ALTER TABLE files RENAME COLUMN hash TO checksum;', 'A newer Moodle-DL made it'),
        (1, 'ALTER TABLE files RENAME COLUMN file_id TO id;', 'Its tables are not those of version 1'),
    ],
)
def test_a_run_changes_nothing_in_a_database_that_it_can_not_use(
    configured, database, workdir, version, change, reason
):
    StateRecorder(*configured)
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute(change)
        connection.execute(f'PRAGMA user_version = {version};')
    content = database.read_bytes()

    result = run_cli('--path', str(workdir))

    assert result.returncode == 1
    assert reason in result.stdout + result.stderr
    assert database.read_bytes() == content
