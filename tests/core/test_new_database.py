"""A new database, and one of an older version, when the program ends in the middle of the work on it."""

import sqlite3

import pytest

from moodle_dl.database import StateRecorder
from tests.conftest import load_configured


class _Ended(Exception):
    pass


def create_and_end_after(statements: int | None, monkeypatch, config, opts) -> int:
    """
    What is not committed by then is lost, like at the end of the process.
    @param statements: None to go on to the end
    @return: How many statements were run
    """
    count = 0
    connect = sqlite3.connect

    class Cursor(sqlite3.Cursor):
        def execute(self, *args):
            nonlocal count
            result = super().execute(*args)
            count += 1
            if count == statements:
                raise _Ended
            return result

    class Connection(sqlite3.Connection):
        def cursor(self):
            return super().cursor(Cursor)

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, 'connect', lambda path: connect(path, factory=Connection))
        StateRecorder(config, opts)
    return count


def test_a_folder_stays_usable_wherever_the_creation_of_its_database_ends(fake_moodle, workdir, monkeypatch):
    config, opts = load_configured(workdir, fake_moodle)
    database = workdir / 'moodle_state.db'
    all_statements = create_and_end_after(None, monkeypatch, config, opts)
    assert all_statements > 10

    for statements in range(1, all_statements + 1):
        database.unlink()
        with pytest.raises(_Ended):
            create_and_end_after(statements, monkeypatch, config, opts)

        assert StateRecorder(config, opts).get_stored_files() == [], f'ended after statement {statements}'
