import contextlib
import errno
import os
import threading
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import ClassVar

_ON_WINDOWS = os.name == 'nt'
if _ON_WINDOWS:
    import msvcrt
else:
    import fcntl

_TAKEN = (errno.EACCES, errno.EAGAIN, errno.EDEADLK)
_MAX_TRIES = 10


class _Result(Enum):
    ACQUIRED = auto()
    TAKEN = auto()
    NOT_SUPPORTED = auto()


@dataclass(frozen=True)
class LeftoverFile:
    """
    The file of a taken lock that does not end by itself, because the drive knows no locks. After a crash somebody has
    to say that nobody works any more, since no program can know it.
    """

    path: Path
    # Number and time of the file, to tell it from a new one at the same place
    identity: tuple[int, int]

    def remove(self) -> bool:
        """
        @return: False if there is another file by now, which belongs to a run that has begun in the meantime, or if
            another window is removing this one
        @raise OSError: It can not be removed. On Windows this is also a sign that somebody still uses it.
        """
        # Without it, a second window that has just looked at the old file could delete the new one of the first.
        guard = self.path.with_name(f'{self.path.name}.{self.identity[0]}-{self.identity[1]}')
        try:
            os.close(os.open(guard, os.O_WRONLY | os.O_CREAT | os.O_EXCL))
        except FileExistsError:
            return False
        try:
            if _identity_of(self.path) != self.identity:
                return False
            self.path.unlink()
        except FileNotFoundError:
            pass
        finally:
            guard.unlink()
        return True


def _identity_of(path: Path) -> tuple[int, int]:
    status = os.stat(path)
    return status.st_ino, status.st_mtime_ns


class FileLock:
    """
    Belongs to one holder, also within a process. The system ends it with the process, so a file that a crash leaves
    behind blocks nobody. If the drive knows no locks, the file itself is the lock and has to be deleted after a crash.
    """

    _paths_held_here: ClassVar[set[Path]] = set()
    _one_change_at_a_time: ClassVar[threading.RLock] = threading.RLock()

    def __init__(self, path: Path):
        self.path = path
        self._descriptor: int | None = None
        self._drive_knows_locks = True
        # After a try that failed. None if the lock ends with its process, as on nearly every drive, or if this process
        # holds it.
        self.leftover: LeftoverFile | None = None

    def try_acquire(self) -> bool:
        "@raise OSError: The file can not be created, for example because the folder is write protected"
        if self._descriptor is not None:
            raise RuntimeError('This lock is already held')
        self.leftover = None
        with self._one_change_at_a_time:
            is_held = self._try_to_hold_the_file()
            if is_held:
                self._paths_held_here.add(self.path)
            elif not self._drive_knows_locks and self.path not in self._paths_held_here:
                with contextlib.suppress(FileNotFoundError):
                    self.leftover = LeftoverFile(self.path, _identity_of(self.path))
        return is_held

    def _try_to_hold_the_file(self) -> bool:
        for number in range(1, _MAX_TRIES + 1):
            descriptor = self._create()
            is_new = descriptor is not None
            if not is_new:
                # Without a file that can be opened, only deleting it helps.
                self._drive_knows_locks = False
                try:
                    descriptor = self._open_existing()
                except FileNotFoundError:
                    # The last holder has just deleted it.
                    continue
                if descriptor is None:
                    return False
            result = _try_to_lock(descriptor)
            self._drive_knows_locks = result is not _Result.NOT_SUPPORTED
            if result is _Result.TAKEN or (result is _Result.NOT_SUPPORTED and not is_new):
                os.close(descriptor)
                return False
            # The last holder can have deleted the file after it was opened here. A lock on it stops nobody.
            # Network drives can have changing file numbers, so this does not go on for ever. The price: if the file is
            # deleted at the same moment in each try, two can hold the lock.
            if result is _Result.NOT_SUPPORTED or self._is_file_of_the_path(descriptor) or number == _MAX_TRIES:
                self._descriptor = descriptor
                return True
            os.close(descriptor)
        return False

    def release(self) -> None:
        "Does nothing if the lock is not held."
        if self._descriptor is None:
            return
        with self._one_change_at_a_time:
            self._delete_and_close_the_file()
            self._paths_held_here.discard(self.path)

    def _delete_and_close_the_file(self) -> None:
        descriptor, self._descriptor = self._descriptor, None
        is_own_file = not self._drive_knows_locks or self._is_file_of_the_path(descriptor)
        # Windows can not delete an open file. If somebody else has opened it by now, it stays there and is his.
        # Everywhere else, the file has to go while it is locked, because it could belong to the next holder afterwards.
        if _ON_WINDOWS:
            os.close(descriptor)
        if is_own_file:
            with contextlib.suppress(OSError):
                self.path.unlink()
        if not _ON_WINDOWS:
            os.close(descriptor)

    def _create(self) -> int | None:
        "@return: None if the file exists"
        try:
            return os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o666)
        except FileExistsError:
            return None

    def _open_existing(self) -> int | None:
        "@return: None if it can not be opened"
        # Network drives lock only files that are open for writing, but the file can belong to another user.
        for mode in (os.O_RDWR, os.O_RDONLY):
            try:
                return os.open(self.path, mode)
            except FileNotFoundError:
                raise
            except OSError:
                continue
        return None

    def _is_file_of_the_path(self, descriptor: int) -> bool:
        try:
            return os.path.samestat(os.fstat(descriptor), os.stat(self.path))
        except OSError:
            return False


def _try_to_lock(descriptor: int) -> _Result:
    try:
        if _ON_WINDOWS:
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            # Not lockf(): its locks do not stop another thread, and end when the process closes the file anywhere.
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        return _Result.TAKEN if error.errno in _TAKEN else _Result.NOT_SUPPORTED
    return _Result.ACQUIRED
