"""
Only one run at a time works with a folder: a sync, a wizard, or something that deletes files or entries. Who does such
a piece of work takes the lock around all of it. The lock ends with the process.
"""

import contextlib
import threading
from collections.abc import Iterator
from pathlib import Path

from moodle_dl.core.session import Session
from moodle_dl.file_lock import FileLock
from moodle_dl.utils import check_debug

_SECONDS_BETWEEN_TRIES = 1


class RunLockedError(Exception):
    "Another run is going on, in this program or in another one."

    def __init__(self, path: Path, only_the_file_counts: bool):
        "@param only_the_file_counts: The drive knows no locks. After a crash somebody has to delete the file."
        super().__init__(f'A downloader is already running. Delete {path} if you think this is wrong.')
        self.path = path
        self.only_the_file_counts = only_the_file_counts


@contextlib.contextmanager
def run_lock(session: Session) -> Iterator[None]:
    "@raise RunLockedError: At once, it does not wait"
    if check_debug():
        # Who debugs the program can stop it at any place for a long time.
        yield
        return
    lock = FileLock(Path(session.config.get_misc_files_path()) / 'running.lock')
    if not lock.try_acquire():
        raise RunLockedError(lock.path, not lock.drive_knows_locks)
    try:
        yield
    finally:
        lock.release()


def check_that_no_run_is_going_on(session: Session) -> None:
    "@raise RunLockedError: One is going on. Without an error, the next moment can bring one, so work needs the lock."
    with run_lock(session):
        pass


def wait_for_the_end_of_other_runs(session: Session, stop: threading.Event) -> None:
    "Blocks until no run is going on, or until `stop` is set."
    while not stop.is_set():
        try:
            check_that_no_run_is_going_on(session)
            return
        except RunLockedError:
            stop.wait(_SECONDS_BETWEEN_TRIES)
