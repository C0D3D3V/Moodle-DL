"""
Databases of older versions. Those of the versions 0, 1, 2, 4 and 5 were written by the releases of that time, with
invented files. No release wrote version 3: it is version 2 after the one statement of that step.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

from moodle_dl.database_schema import CURRENT_VERSION

# Each needs its file, also the one before a new version.
OLDER_VERSIONS = range(CURRENT_VERSION)

_FOLDER = Path(__file__).parent / 'fixtures' / 'databases'


def load_old_database(path: Path, version: int, *changes: str) -> None:
    "@param changes: Statements to run afterwards"
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript((_FOLDER / f'version_{version}.sql').read_text(encoding='utf-8'))
        for statement in changes:
            connection.execute(statement)
        connection.commit()


def interrupt_after_commit(monkeypatch, path: Path) -> None:
    "Like Ctrl+C while SQLite writes: Python raises it when the commit has returned."
    connect = sqlite3.connect

    class Connection(sqlite3.Connection):
        def commit(self):
            super().commit()
            raise KeyboardInterrupt

    def connect_to(database, *args, **kwargs):
        factory = {'factory': Connection} if str(database) == str(path) else {}
        return connect(database, *args, **kwargs, **factory)

    monkeypatch.setattr(sqlite3, 'connect', connect_to)
