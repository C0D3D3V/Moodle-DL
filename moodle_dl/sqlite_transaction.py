import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager

LARGEST_NUMBER_IN_DATABASE = 2**63 - 1


def fits_into_database(number: int) -> bool:
    return abs(number) <= LARGEST_NUMBER_IN_DATABASE


def error_code(error: sqlite3.Error) -> int:
    "@return: One of the codes like sqlite3.SQLITE_BUSY, 0 for an error that does not come from SQLite"
    # The lower byte is the kind of the error.
    return (getattr(error, 'sqlite_errorcode', None) or 0) & 0xFF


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
