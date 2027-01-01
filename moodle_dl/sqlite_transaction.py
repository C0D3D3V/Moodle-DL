import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager


@contextmanager
def transaction(db_file: str) -> Iterator[sqlite3.Cursor]:
    "Commit on success. On an error, roll back and close, because an open transaction locks the database."
    conn = sqlite3.connect(db_file)
    try:
        # A cursor that still has rows would keep the file open after the close, and Windows renames no open file.
        with conn, closing(conn.cursor()) as cursor:
            yield cursor
    finally:
        conn.close()
