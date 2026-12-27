import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def transaction(db_file: str) -> Iterator[sqlite3.Cursor]:
    "Commit on success. On an error, roll back and close, because an open transaction locks the database."
    conn = sqlite3.connect(db_file)
    try:
        with conn:
            yield conn.cursor()
    finally:
        conn.close()
