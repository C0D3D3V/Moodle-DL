"""
Every database that a release has left behind is brought to the current version without a loss, also one whose update
was cut off. What can not be handled safely stays byte for byte as it was.
"""

import re
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing, suppress
from pathlib import Path

import pytest

from moodle_dl import database_schema
from moodle_dl.database_schema import CURRENT_VERSION, STEPS, UnsuitableDatabaseError, bring_up_to_date
from moodle_dl.failures import RunFailureKind, classify_failed_run
from tests.old_databases import OLDER_VERSIONS, load_old_database
from tests.other_program import OtherProgram
from tests.waiting import LIMIT_SECONDS

NEW_COLUMNS = {'hash': None, 'moved': 0, 'old_file_id': None, 'section_id': 0, 'parent_section_name': ''}

ADD_HASH = 'ALTER TABLE files ADD COLUMN hash text NULL;'
ADD_MOVED = 'ALTER TABLE files ADD COLUMN moved integer DEFAULT 0 NOT NULL;'
ADD_SECTION_ID = 'ALTER TABLE files ADD COLUMN section_id integer DEFAULT 0 NOT NULL;'
ADD_PARENT = "ALTER TABLE files ADD COLUMN parent_section_name text DEFAULT '' NOT NULL;"
DROP_INDEXES = ('DROP INDEX idx_module_id;', 'DROP INDEX idx_course_id;')
RENAME = 'ALTER TABLE files RENAME TO old_files;'
COLUMNS_OF_VERSION_0 = """course_id integer NOT NULL, course_fullname integer NOT NULL, module_id integer NOT NULL,
    section_name text NOT NULL, module_name text NOT NULL, content_filepath text NOT NULL,
    content_filename text NOT NULL, content_fileurl text NOT NULL, content_filesize integer NOT NULL,
    content_timemodified integer NOT NULL, module_modname text NOT NULL, content_type text NOT NULL,
    content_isexternalfile text NOT NULL, saved_to text NOT NULL, time_stamp integer NOT NULL,
    modified integer DEFAULT 0 NOT NULL, deleted integer DEFAULT 0 NOT NULL, notified integer DEFAULT 0 NOT NULL"""
CREATE_VERSION_0 = f'CREATE TABLE files ({COLUMNS_OF_VERSION_0});'
CREATE_VERSION_4 = f"""CREATE TABLE files (file_id INTEGER PRIMARY KEY AUTOINCREMENT, {COLUMNS_OF_VERSION_0},
    hash text NULL, old_file_id integer NULL, moved integer DEFAULT 0 NOT NULL);"""

# The releases up to 2.3.13 saved each statement by itself. If they ended in between, they left these.
HALF_MADE = {
    'hash without version 1': (0, ADD_HASH),
    'moved without version 2': (1, ADD_MOVED),
    'files renamed': (3, RENAME),
    'files renamed, and the old program started again': (3, RENAME, CREATE_VERSION_0),
    'new table still empty': (3, RENAME, CREATE_VERSION_4),
    'section_id without version 5': (4, ADD_SECTION_ID),
    'parent_section_name without version 6': (5, ADD_PARENT),
}

UNSUITABLE = {
    # It could be version 2 or 3, and "modified" means something else in each.
    'version 2 that says 0': (2, 'PRAGMA user_version = 0;'),
    'version 1 that says 3': (1, 'PRAGMA user_version = 3;'),
    'version 3 that says 6': (3, 'PRAGMA user_version = 6;'),
    'version below 0': (0, 'PRAGMA user_version = -7;'),
    'no files': (5, 'DROP TABLE files;'),
    'another table for links': (5, 'CREATE TABLE moves_with_outdated_links (something text);'),
    'file_id added by hand': (2, 'ALTER TABLE files ADD COLUMN file_id integer;'),
    'section_id added by hand': (2, ADD_SECTION_ID),
    'unknown column before the new table': (3, 'ALTER TABLE files ADD COLUMN note text;'),
}


@pytest.fixture
def database(tmp_path) -> Path:
    return tmp_path / 'moodle_state.db'


def load_rows(path: Path, table: str = 'files') -> list[dict]:
    with closing(sqlite3.connect(path)) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(f'SELECT * FROM {table} ORDER BY rowid;')]


def load_columns(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as connection:
        return {row[1] for row in connection.execute('PRAGMA table_info(files);')}


def load_shape(path: Path) -> tuple[int, dict[str, str]]:
    "@return: The version, and how each table and index was created"
    with closing(sqlite3.connect(path)) as connection:
        created = dict(connection.execute('SELECT name, sql FROM sqlite_master;'))
        version = connection.execute('PRAGMA user_version;').fetchone()[0]
    return version, {name: re.sub(r'\s+', ' ', sql or '').replace('"files"', 'files') for name, sql in created.items()}


def as_current_rows(rows: list[dict], version: int) -> list[dict]:
    "@param rows: Those of an older version"
    return [
        NEW_COLUMNS | {'file_id': number} | row | ({'modified': 0} if version < 3 else {})
        for number, row in enumerate(rows, 1)
    ]


def execute(path: Path, *statements: str) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        for statement in statements:
            connection.execute(statement)


def shape_of_a_new_database(folder: Path) -> tuple[int, dict[str, str]]:
    path = folder / 'new.db'
    bring_up_to_date(str(path))
    return load_shape(path)


def assert_refused(path: Path) -> str:
    "@return: The message"
    content = path.read_bytes()
    with pytest.raises(RuntimeError) as caught:
        bring_up_to_date(str(path))
    assert path.read_bytes() == content
    assert isinstance(caught.value.__cause__, UnsuitableDatabaseError)
    assert str(caught.value).endswith(' Nothing was changed.')
    assert classify_failed_run(caught.value) is RunFailureKind.DATABASE
    return str(caught.value)


def test_a_new_database_is_complete_after_the_first_opening(database):
    bring_up_to_date(str(database))
    content = database.read_bytes()

    version, created = load_shape(database)
    bring_up_to_date(str(database))

    assert version == CURRENT_VERSION
    assert {'files', 'idx_module_id', 'idx_course_id'} <= created.keys()
    assert database.read_bytes() == content


@pytest.mark.parametrize('version', OLDER_VERSIONS)
def test_an_older_database_keeps_all_entries(database, tmp_path, version):
    load_old_database(database, version)
    expected = as_current_rows(load_rows(database), version)
    assert len(expected) >= 5

    bring_up_to_date(str(database))

    assert load_rows(database) == expected
    assert load_shape(database) == shape_of_a_new_database(tmp_path)


@pytest.mark.parametrize('version', OLDER_VERSIONS)
def test_an_older_database_is_complete_after_the_first_opening(database, version):
    load_old_database(database, version)
    bring_up_to_date(str(database))
    content = database.read_bytes()

    bring_up_to_date(str(database))

    assert database.read_bytes() == content


@pytest.mark.parametrize('version', OLDER_VERSIONS[:-1])
def test_one_step_leads_to_the_columns_of_the_next_release(database, tmp_path, version):
    load_old_database(database, version)
    load_old_database(tmp_path / 'next.db', version + 1)

    with closing(sqlite3.connect(database)) as connection, connection:
        STEPS[version](connection.cursor())

    assert load_columns(database) == load_columns(tmp_path / 'next.db')


@pytest.mark.parametrize('version', OLDER_VERSIONS)
def test_a_step_keeps_all_entries_and_can_be_repeated(database, version):
    load_old_database(database, version)
    expected = as_current_rows(load_rows(database), version)

    for _ in range(2):
        with closing(sqlite3.connect(database)) as connection, connection:
            STEPS[version](connection.cursor())

        rows = load_rows(database)
        columns = rows[0].keys()
        # Only the step to version 3 changes a value.
        changed = {} if version == 2 else {'modified'}
        assert [{name: row[name] for name in columns - changed} for row in rows] == [
            {name: row[name] for name in columns - changed} for row in expected
        ]


def test_no_step_takes_a_column_away(database, tmp_path):
    "Older releases go on with a newer database, see STEPS."
    bring_up_to_date(str(database))

    for version in OLDER_VERSIONS:
        older = tmp_path / f'{version}.db'
        load_old_database(older, version)
        assert load_columns(older) <= load_columns(database)


@pytest.mark.parametrize('name', HALF_MADE)
def test_a_half_made_update_of_an_older_release_is_finished(database, tmp_path, name):
    version, *changes = HALF_MADE[name]
    load_old_database(database, version)
    expected = as_current_rows(load_rows(database), version)
    execute(database, *changes)

    bring_up_to_date(str(database))

    assert load_rows(database) == expected
    assert load_shape(database) == shape_of_a_new_database(tmp_path)


@pytest.mark.parametrize('name', HALF_MADE)
def test_a_new_database_that_an_older_release_left_half_made_is_finished(database, tmp_path, name):
    version, *changes = HALF_MADE[name]
    load_old_database(database, version, 'DELETE FROM files;', *changes)

    bring_up_to_date(str(database))

    assert load_rows(database) == []
    assert load_shape(database) == shape_of_a_new_database(tmp_path)


@pytest.mark.parametrize('number', range(-1, CURRENT_VERSION + 1))
@pytest.mark.parametrize('version', [4, 5, CURRENT_VERSION])
def test_the_columns_count_if_the_number_is_wrong(database, tmp_path, version, number):
    "A copy made with the command .dump of SQLite has the number 0."
    load_old_database(database, min(version, OLDER_VERSIONS[-1]))
    if version == CURRENT_VERSION:
        bring_up_to_date(str(database))
    execute(database, 'UPDATE files SET modified = 1 WHERE file_id = 2;', f'PRAGMA user_version = {number};')
    expected = as_current_rows(load_rows(database), version)

    bring_up_to_date(str(database))

    assert load_rows(database) == expected
    assert load_shape(database) == shape_of_a_new_database(tmp_path)


@pytest.mark.parametrize('number', [0, 3, 5, CURRENT_VERSION])
@pytest.mark.parametrize('create_files', [CREATE_VERSION_0, CREATE_VERSION_4, None])
@pytest.mark.parametrize('has_indexes', [True, False])
def test_entries_left_in_old_files_come_back(database, tmp_path, number, create_files, has_indexes):
    load_old_database(database, 5)
    bring_up_to_date(str(database))
    expected = load_rows(database)
    if not has_indexes:
        execute(database, *DROP_INDEXES)
    execute(database, RENAME, *([create_files] if create_files else []), f'PRAGMA user_version = {number};')

    bring_up_to_date(str(database))

    assert load_rows(database) == expected
    assert load_shape(database) == shape_of_a_new_database(tmp_path)


@pytest.fixture
def current_database(database) -> Path:
    load_old_database(database, 5)
    bring_up_to_date(str(database))
    return database


def copy_by_hand(path: Path, with_key: bool) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        sql = connection.execute("SELECT sql FROM sqlite_master WHERE name = 'files';").fetchone()[0]
        if with_key:
            connection.execute(sql.replace('files', 'old_files', 1))
            connection.execute('INSERT INTO old_files SELECT * FROM files;')
        else:
            connection.execute('CREATE TABLE old_files AS SELECT * FROM files;')


@pytest.mark.parametrize(
    ('deleted', 'with_key'), [('WHERE file_id = 1', True), ('WHERE file_id = 1', False), ('', False)]
)
def test_a_copy_that_somebody_made_by_hand_is_left_alone(current_database, deleted, with_key):
    copy_by_hand(current_database, with_key)
    execute(current_database, f'DELETE FROM files {deleted};')
    content = current_database.read_bytes()

    bring_up_to_date(str(current_database))

    assert current_database.read_bytes() == content


def test_a_copy_with_its_key_comes_back_if_files_is_empty(current_database):
    """
    It looks the same as entries that two 2.3.13 at the same time have left in old_files. Those count more than a copy
    that somebody made by hand, because without them everything would be downloaded again.
    """
    expected = load_rows(current_database)
    copy_by_hand(current_database, with_key=True)
    execute(current_database, 'DELETE FROM files;')

    bring_up_to_date(str(current_database))

    assert load_rows(current_database) == expected


def test_entries_in_old_files_are_not_hidden_if_nothing_tells_whose_they_are(database):
    load_old_database(database, 3, *DROP_INDEXES, RENAME, CREATE_VERSION_4)

    assert '"old_files" has entries too' in assert_refused(database)


@pytest.mark.parametrize('with_key', [True, False])
@pytest.mark.parametrize('number', [0, 3])
def test_a_copy_made_by_hand_is_no_obstacle_if_the_number_is_wrong(current_database, number, with_key):
    expected = load_rows(current_database)
    copy_by_hand(current_database, with_key)
    execute(current_database, f'PRAGMA user_version = {number};')

    bring_up_to_date(str(current_database))

    assert load_rows(current_database) == load_rows(current_database, 'old_files') == expected
    assert load_shape(current_database)[0] == CURRENT_VERSION


def test_a_table_without_its_key_is_only_used_if_the_number_fits(current_database):
    execute(
        current_database,
        'CREATE TABLE copy AS SELECT * FROM files;',
        'DROP TABLE files;',
        'ALTER TABLE copy RENAME TO files;',
    )
    expected = load_rows(current_database)
    bring_up_to_date(str(current_database))
    assert load_rows(current_database) == expected

    execute(current_database, 'PRAGMA user_version = 0;')
    assert_refused(current_database)


@pytest.mark.parametrize('version', OLDER_VERSIONS)
@pytest.mark.parametrize(
    'changes',
    [
        ('ALTER TABLE files RENAME COLUMN saved_to TO Saved_To;',),
        ('ALTER TABLE files RENAME TO something;', 'ALTER TABLE something RENAME TO Files;'),
    ],
)
def test_names_in_upper_case_are_the_same_names(database, version, changes):
    load_old_database(database, version)
    expected = as_current_rows(load_rows(database), version)
    execute(database, *changes)

    bring_up_to_date(str(database))
    content = database.read_bytes()
    bring_up_to_date(str(database))

    assert [{name.lower(): value for name, value in row.items()} for row in load_rows(database)] == expected
    assert database.read_bytes() == content


def add_things(cursor: sqlite3.Cursor) -> None:
    cursor.execute('CREATE TABLE IF NOT EXISTS Things (name text);')


def mark_as_notified(cursor: sqlite3.Cursor) -> None:
    cursor.execute('UPDATE files SET notified = 1;')


def add_reason_of_a_move(cursor: sqlite3.Cursor) -> None:
    if 'reason' not in {row[1] for row in cursor.execute('PRAGMA table_info(moves_with_outdated_links);').fetchall()}:
        cursor.execute("ALTER TABLE moves_with_outdated_links ADD COLUMN reason text DEFAULT '' NOT NULL;")


STEPS_WITHOUT_A_COLUMN_OF_FILES = [add_things, mark_as_notified, add_reason_of_a_move]


@pytest.fixture
def next_step(request, monkeypatch):
    monkeypatch.setattr(database_schema, 'STEPS', (*STEPS, request.param))
    monkeypatch.setattr(database_schema, 'CURRENT_VERSION', CURRENT_VERSION + 1)
    database_schema._columns_of_version.cache_clear()
    yield request.param
    database_schema._columns_of_version.cache_clear()


@pytest.mark.parametrize('next_step', [add_things], indirect=True)
@pytest.mark.parametrize('newer_by', [0, 1])
def test_a_table_of_a_new_step_is_missed_without_an_entry_elsewhere(database, next_step, newer_by):
    bring_up_to_date(str(database))
    execute(database, 'DROP TABLE Things;', f'PRAGMA user_version = {CURRENT_VERSION + 1 + newer_by};')

    assert_refused(database)


def has_done(step, path: Path) -> bool:
    if step is add_things:
        return 'Things' in load_shape(path)[1]
    if step is add_reason_of_a_move:
        return 'reason text' in load_shape(path)[1]['moves_with_outdated_links']
    return all(row['notified'] == 1 for row in load_rows(path))


@pytest.mark.parametrize('next_step', STEPS_WITHOUT_A_COLUMN_OF_FILES, indirect=True)
@pytest.mark.parametrize('number', [0, 4, CURRENT_VERSION])
def test_a_new_step_that_adds_no_column_runs_on_a_current_database(current_database, next_step, number):
    # Fails if the fixtures were made in the other order.
    assert not has_done(next_step, current_database)
    expected = [row | {'notified': 0} for row in load_rows(current_database)]
    execute(current_database, f'PRAGMA user_version = {number};')

    bring_up_to_date(str(current_database))

    assert has_done(next_step, current_database)
    assert load_shape(current_database)[0] == CURRENT_VERSION + 1
    assert [row | {'notified': 0} for row in load_rows(current_database)] == expected


def test_entries_in_both_tables_stay_untouched(database):
    load_old_database(database, 3, RENAME, CREATE_VERSION_4)
    names = ', '.join(load_rows(database, 'old_files')[0])
    execute(database, f'INSERT INTO files ({names}) SELECT {names} FROM old_files LIMIT 1;')

    message = assert_refused(database)

    assert message.startswith(f'Could not update the database from version 3 to {CURRENT_VERSION}: ')
    assert '"old_files" has entries too' in message
    assert 'Please keep this file and report the problem at https://' in message


def test_an_empty_table_beside_the_entries_is_no_obstacle(database):
    load_old_database(database, 3)
    expected = as_current_rows(load_rows(database), 3)
    execute(database, 'CREATE TABLE old_files AS SELECT * FROM files WHERE 0;')

    bring_up_to_date(str(database))

    assert load_rows(database) == expected


@pytest.mark.parametrize('name', UNSUITABLE)
def test_tables_of_another_version_stay_untouched(database, name):
    load_old_database(database, *UNSUITABLE[name])

    message = assert_refused(database)

    assert re.match('Could not (update|complete) the database', message)
    assert 'Please keep this file' in message


@pytest.mark.parametrize(
    'change',
    [
        'ALTER TABLE files RENAME TO entries;',
        'ALTER TABLE files RENAME COLUMN saved_to TO path;',
        'DROP TABLE moves_with_outdated_links;',
    ],
)
def test_a_newer_database_that_lacks_something_stays_untouched(database, change):
    bring_up_to_date(str(database))
    execute(database, change, f'PRAGMA user_version = {CURRENT_VERSION + 3};')

    message = assert_refused(database)

    assert message.startswith('Could not open the database: A newer Moodle-DL made it')
    assert f'version {CURRENT_VERSION + 3}' in message
    assert 'Please update Moodle-DL.' in message


def test_a_newer_database_with_more_columns_is_used_as_it_is(database):
    bring_up_to_date(str(database))
    execute(
        database,
        "ALTER TABLE files ADD COLUMN something_new text DEFAULT '' NOT NULL;",
        'DROP INDEX idx_module_id;',
        f'PRAGMA user_version = {CURRENT_VERSION + 1};',
    )
    content = database.read_bytes()

    bring_up_to_date(str(database))

    assert database.read_bytes() == content


def test_a_program_that_holds_the_database_is_named_as_the_reason(database, monkeypatch):
    load_old_database(database, 4)
    connect = sqlite3.connect
    with closing(connect(database)) as other_program, monkeypatch.context() as patch:
        other_program.execute('BEGIN IMMEDIATE;')
        patch.setattr(sqlite3, 'connect', lambda path: connect(path, timeout=0))

        with pytest.raises(RuntimeError) as caught:
            bring_up_to_date(str(database))

    assert str(caught.value) == (
        f'Could not update the database from version 4 to {CURRENT_VERSION}, because another program is using it:'
        ' database is locked'
    )


# A later version can lack only a column, and that needs no new page. Up to version 5 the tables for links are missing.
@pytest.mark.parametrize('version', range(6))
@pytest.mark.parametrize('has_room_for_the_copy', [True, False])
def test_an_older_database_stays_as_it_was_if_the_disk_is_full(database, monkeypatch, version, has_room_for_the_copy):
    load_old_database(database, version)
    content = database.read_bytes()
    connect = sqlite3.connect

    def connect_with_a_full_disk(path):
        connection = connect(path)
        if path == str(database) or (path != ':memory:' and not has_room_for_the_copy):
            # SQLite raises it to the current size and allows no page more.
            connection.execute('PRAGMA max_page_count = 1;')
        return connection

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, 'connect', connect_with_a_full_disk)
        with pytest.raises(RuntimeError) as caught:
            bring_up_to_date(str(database))

    task = f'Could not update the database from version {version} to {CURRENT_VERSION}'
    assert str(caught.value) == (
        f'{task}: database or disk is full'
        if has_room_for_the_copy
        else f'{task}, because no copy of it can be made before: database or disk is full. Nothing was changed.'
        ' Usually the disk is full, or Moodle-DL may not write into the folder of the database.'
    )
    assert classify_failed_run(caught.value) is RunFailureKind.DISK_FULL
    assert database.read_bytes() == content
    assert list(database.parent.iterdir()) == [database]


def test_a_new_database_in_a_missing_folder_says_what_failed(tmp_path):
    with pytest.raises(RuntimeError, match=r'^Could not open the database: unable to open database file$'):
        bring_up_to_date(str(tmp_path / 'missing' / 'moodle_state.db'))


# Ends like a crash: nothing is rolled back or closed, so the next start finds what is on the disk.
PROGRAM_THAT_ENDS = """
import os, sqlite3, sys
from moodle_dl.database_schema import bring_up_to_date
connect, statements = sqlite3.connect, 0
class Cursor(sqlite3.Cursor):
    def execute(self, *args):
        global statements
        result = super().execute(*args)
        statements += 1
        if statements == int(sys.argv[2]):
            os._exit(7)
        return result
class Connection(sqlite3.Connection):
    def cursor(self):
        # Without room in the memory, changes reach the file before the end of the transaction.
        self.execute('PRAGMA cache_size = 1;')
        return super().cursor(Cursor)
sqlite3.connect = lambda path: connect(path) if path == ':memory:' else connect(path, factory=Connection)
bring_up_to_date(sys.argv[1])
print(statements)
"""


def run_program_that_ends(path: Path, statements: int) -> subprocess.CompletedProcess:
    "@param statements: 0 to go on to the end"
    return subprocess.run(
        [sys.executable, '-c', PROGRAM_THAT_ENDS, str(path), str(statements)],
        capture_output=True,
        text=True,
        timeout=LIMIT_SECONDS,
    )


def test_a_process_that_ends_in_the_middle_loses_nothing(database):
    load_old_database(database, 3)
    # Enough to fill more pages than the program keeps in the memory
    execute(database, *['INSERT INTO files SELECT * FROM files;'] * 6)
    content = database.read_bytes()
    expected = as_current_rows(load_rows(database), 3)
    all_statements = int(run_program_that_ends(database, 0).stdout)
    assert load_rows(database) == expected

    for statements in range(1, all_statements + 1):
        database.write_bytes(content)
        assert run_program_that_ends(database, statements).returncode == 7

        bring_up_to_date(str(database))

        assert load_rows(database) == expected, f'ended after statement {statements} of {all_statements}'


COLUMNS_COPIED_BY_2_3_13 = """course_id, course_fullname, module_id, section_name, module_name, content_filepath,
    content_filename, content_fileurl, content_filesize, content_timemodified, module_modname, content_type,
    content_isexternalfile, saved_to, time_stamp, modified, deleted, notified, hash, moved"""
STEPS_OF_2_3_13 = (
    (ADD_HASH,),
    (ADD_MOVED,),
    ('UPDATE files SET modified = 0 WHERE modified = 1;',),
    (
        RENAME,
        CREATE_VERSION_4.replace('CREATE TABLE', 'CREATE TABLE IF NOT EXISTS'),
        f'INSERT INTO files ({COLUMNS_COPIED_BY_2_3_13}) SELECT * FROM old_files;',
        'DROP TABLE old_files;',
    ),
    (ADD_SECTION_ID,),
)


def open_like_2_3_13(path: Path) -> Iterator[None]:
    "Stops before each statement, and at the end."
    with closing(sqlite3.connect(path, timeout=0)) as connection:
        for statement in (
            CREATE_VERSION_0.replace('CREATE TABLE', 'CREATE TABLE IF NOT EXISTS'),
            'CREATE INDEX IF NOT EXISTS idx_module_id ON files (module_id);',
            'CREATE INDEX IF NOT EXISTS idx_course_id ON files (course_id);',
        ):
            yield
            connection.execute(statement)
        yield
        version = connection.execute('PRAGMA user_version;').fetchone()[0]
        for number, statements in enumerate(STEPS_OF_2_3_13[version:], version + 1):
            for statement in (*statements, f'PRAGMA user_version = {number};'):
                yield
                connection.execute(statement)
            connection.commit()
    yield


@pytest.mark.parametrize('next_step', STEPS_WITHOUT_A_COLUMN_OF_FILES, indirect=True)
@pytest.mark.parametrize('version', [None, *OLDER_VERSIONS])
def test_a_new_step_is_not_lost_beside_an_older_release(database, monkeypatch, next_step, version):
    for stop, _ in update_beside_2_3_13(database, monkeypatch, version):
        assert has_done(next_step, database), f'stopped before statement {stop}'


@pytest.mark.parametrize('starts_again', [False, True])
@pytest.mark.parametrize('version', OLDER_VERSIONS[:5])
def test_two_older_releases_at_the_same_moment_lose_nothing(database, version, starts_again):
    """
    The second one updates the database while the first one stops before a statement. The first one can then take the
    finished table, which has no index yet, for the one of version 3, and leave all entries in old_files.
    """
    load_old_database(database, version)
    content = database.read_bytes()
    expected = as_current_rows(load_rows(database), version)
    all_stops = len(list(open_like_2_3_13(database)))

    for stop in range(1, all_stops + 1):
        database.write_bytes(content)
        with closing(open_like_2_3_13(database)) as first:
            for _ in range(stop):
                next(first)
            for release in (open_like_2_3_13(database), first, *([open_like_2_3_13(database)] if starts_again else [])):
                with suppress(sqlite3.Error):
                    list(release)

        bring_up_to_date(str(database))

        assert load_rows(database) == expected, f'stopped before statement {stop}'


@pytest.mark.parametrize('version', [None, *OLDER_VERSIONS])
def test_an_older_release_that_updates_at_the_same_moment_does_no_harm(database, monkeypatch, version):
    for stop, expected in update_beside_2_3_13(database, monkeypatch, version):
        assert load_rows(database) == expected, f'stopped before statement {stop}'
        assert load_shape(database)[0] == CURRENT_VERSION


def update_beside_2_3_13(database: Path, monkeypatch, version: int | None) -> Iterator[tuple[int, list[dict]]]:
    """
    Each time, 2.3.13 stops before another statement, and this release updates the database in between and afterwards.
    @return: The statement, and the expected entries
    """
    connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, 'connect', lambda path, timeout=0: connect(path, timeout=timeout))

    def prepare() -> list[dict]:
        database.unlink(missing_ok=True)
        if version is None:
            return []
        load_old_database(database, version)
        return as_current_rows(load_rows(database), version)

    prepare()
    all_stops = len(list(open_like_2_3_13(database)))

    for stop in range(1, all_stops + 1):
        expected = prepare()
        with closing(open_like_2_3_13(database)) as older_release:
            for _ in range(stop):
                next(older_release)
            # Each of them may fail while the other one is at work.
            with suppress(RuntimeError):
                bring_up_to_date(str(database))
            with suppress(sqlite3.Error):
                list(older_release)

        bring_up_to_date(str(database))

        yield stop, expected


PROGRAM_THAT_WAITS_FOR_THE_DATABASE = """
import sqlite3
from moodle_dl.database_schema import bring_up_to_date
connect = sqlite3.connect
class Cursor(sqlite3.Cursor):
    def execute(self, statement, *args):
        if statement.startswith('BEGIN'):
            say_ready()
        return super().execute(statement, *args)
class Connection(sqlite3.Connection):
    def cursor(self):
        return super().cursor(Cursor)
sqlite3.connect = lambda path: connect(path, timeout=300, factory=Connection)
bring_up_to_date(sys.argv[1])
Path(sys.argv[2]).touch()
"""


def test_a_newer_program_that_was_faster_is_not_undone(database, monkeypatch):
    load_old_database(database, 5)
    connect = sqlite3.connect

    class Connection(sqlite3.Connection):
        def cursor(self):
            return super().cursor(Cursor)

    class Cursor(sqlite3.Cursor):
        def execute(self, statement, *args):
            if statement.startswith('BEGIN'):
                with monkeypatch.context() as patch:
                    patch.setattr(sqlite3, 'connect', connect)
                    bring_up_to_date(str(database))
                    execute(database, f'PRAGMA user_version = {CURRENT_VERSION + 1};')
            return super().execute(statement, *args)

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, 'connect', lambda path: connect(path, factory=Connection))
        bring_up_to_date(str(database))

    assert load_shape(database)[0] == CURRENT_VERSION + 1


@pytest.mark.parametrize('version', [None, 0, 3, 5])
def test_two_programs_at_once_update_a_database_without_a_loss(database, tmp_path, version):
    "Both have seen the old version before one of them may begin."
    expected = []
    if version is not None:
        load_old_database(database, version)
        expected = as_current_rows(load_rows(database), version)
    programs = []
    try:
        with closing(sqlite3.connect(database)) as this_program:
            this_program.execute('BEGIN IMMEDIATE;')
            for number in range(2):
                arguments = str(database), str(tmp_path / f'{number} is done')
                programs.append(
                    OtherProgram(tmp_path / f'signs {number}', PROGRAM_THAT_WAITS_FOR_THE_DATABASE, *arguments)
                )
            this_program.rollback()
        for number, program in enumerate(programs):
            program.let_it_end()
            assert (tmp_path / f'{number} is done').exists()
    finally:
        for program in programs:
            program.clean_up()

    assert load_rows(database) == expected
    assert load_shape(database) == shape_of_a_new_database(tmp_path)
    assert len(list(tmp_path.glob('moodle_state.*'))) == (1 if version is None else 2), 'one copy and nothing else'
