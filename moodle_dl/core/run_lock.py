"""
Only one run at a time works with a folder: a sync, a wizard, or something that deletes files or entries. Who does such
a piece of work takes the lock around all of it. The lock ends with the process.
"""

import contextlib
import threading
from collections.abc import Iterator
from pathlib import Path

from moodle_dl.core.moved_folder import find_misc_files_folder
from moodle_dl.core.session import Session
from moodle_dl.file_lock import FileLock, LeftoverFile

_SECONDS_BETWEEN_TRIES = 1


class RunLockedError(Exception):
    "Another run is going on, in this program or in another one."

    def __init__(self, path: Path, leftover: LeftoverFile | None, is_of_another_user: bool = False):
        """
        @param leftover: None if the lock ends with the other run. Otherwise its file can be left over from a crash. If
            the user is sure that nobody works any more, leftover.remove() makes the folder free.
        @param is_of_another_user: Another user of the system has started the run, and nobody can know from here whether
            it still works
        """
        super().__init__(f'A downloader is already running. Delete {path} if you think this is wrong.')
        self.leftover = leftover
        self.is_of_another_user = is_of_another_user


@contextlib.contextmanager
def run_lock(session: Session) -> Iterator[None]:
    "@raise RunLockedError: At once, it does not wait"
    lock = FileLock(find_misc_files_folder(session) / 'running.lock')
    if not lock.try_acquire():
        raise RunLockedError(lock.path, lock.leftover, lock.is_of_another_user)
    try:
        yield
    finally:
        lock.release()


def check_that_no_run_is_going_on(session: Session) -> None:
    """
    Takes the lock for a moment, so a run that starts in exactly this moment is refused.
    @raise RunLockedError: One is going on. Without an error, the next moment can bring one, so work needs the lock.
    """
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
