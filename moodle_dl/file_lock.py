import contextlib
import errno
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import ClassVar, TypeVar

_ON_WINDOWS = os.name == 'nt'
if _ON_WINDOWS:
    import msvcrt
else:
    import fcntl

_TAKEN = (errno.EACCES, errno.EAGAIN, errno.EDEADLK)
_NOT_SUPPORTED = (errno.ENOLCK, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL)
_MAX_TRIES = 10
# Elsewhere, a refused deletion is about rights, and trying again does not help.
_MAX_DELETIONS = 10 if _ON_WINDOWS else 1
_SECONDS_BETWEEN_DELETIONS = 0.05

# Windows does not delete an open file, so no thread of this process looks at one while another one changes it.
_one_change_at_a_time = threading.RLock()

_T = TypeVar('_T')


class _Result(Enum):
    ACQUIRED = auto()
    TAKEN = auto()
    OF_ANOTHER_USER = auto()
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
        with _one_change_at_a_time:
            try:
                os.close(os.open(guard, os.O_WRONLY | os.O_CREAT | os.O_EXCL))
            except FileExistsError:
                return False
            try:
                return _repeat_while_refused(self._delete_if_unchanged)
            finally:
                _repeat_while_refused(guard.unlink)

    def _delete_if_unchanged(self) -> bool:
        try:
            # Not os.stat(): on a network drive it can still answer with the file that was there some seconds ago.
            with open(self.path, 'rb') as file:
                if _identity_of(file.fileno()) != self.identity:
                    return False
            self.path.unlink()
        except FileNotFoundError:
            pass
        return True


def _identity_of(descriptor: int) -> tuple[int, int]:
    status = os.fstat(descriptor)
    return status.st_ino, status.st_mtime_ns


def _repeat_while_refused(delete: Callable[[], _T]) -> _T:
    "Windows refuses to delete a file while another program looks at it, which lasts only for a moment."
    for _ in range(_MAX_DELETIONS - 1):
        try:
            return delete()
        except PermissionError:
            time.sleep(_SECONDS_BETWEEN_DELETIONS)
    return delete()


class FileLock:
    """
    Belongs to one holder, also within a process. The system ends it with the process, so a file that a crash leaves
    behind blocks nobody, except if it belongs to another user and can not be opened. If the drive knows no locks, the
    file itself is the lock and has to be deleted after a crash.
    """

    _paths_held_here: ClassVar[set[Path]] = set()

    def __init__(self, path: Path):
        self.path = path
        self._descriptor: int | None = None
        # Both are set by a try that failed, and only if nobody can know whether the holder still works. In all other
        # cases the lock ends with its process, or this process holds it.
        self.leftover: LeftoverFile | None = None
        self.is_of_another_user = False

    def try_acquire(self) -> bool:
        "@raise OSError: The file can not be created or locked, for example because the folder is write protected"
        if self._descriptor is not None:
            raise RuntimeError('This lock is already held')
        with _one_change_at_a_time:
            self.leftover = None
            result = self._try_to_hold_the_file()
            if result is _Result.ACQUIRED:
                self._paths_held_here.add(self.path)
            elif self.path in self._paths_held_here:
                self.leftover, result = None, _Result.TAKEN
            self.is_of_another_user = result is _Result.OF_ANOTHER_USER
        return result is _Result.ACQUIRED

    def _try_to_hold_the_file(self) -> _Result:
        for number in range(1, _MAX_TRIES + 1):
            descriptor, is_new, is_writable = self._create(), True, True
            if descriptor is None:
                is_new = False
                try:
                    descriptor, is_writable = self._open_existing()
                except FileNotFoundError:
                    # The last holder has just deleted it.
                    continue
                except PermissionError:
                    return _Result.OF_ANOTHER_USER
            try:
                result = _try_to_lock(descriptor)
            except OSError:
                os.close(descriptor)
                raise
            if result is _Result.NOT_SUPPORTED and not is_new:
                if is_writable:
                    self.leftover = LeftoverFile(self.path, _identity_of(descriptor))
                else:
                    result = _Result.OF_ANOTHER_USER
                os.close(descriptor)
                return result
            if result in (_Result.TAKEN, _Result.OF_ANOTHER_USER):
                os.close(descriptor)
                return result
            # The last holder can have deleted the file after it was opened here. A lock on it stops nobody.
            # Network drives can have changing file numbers, so this does not go on for ever. The price: if the file is
            # deleted at the same moment in each try, two can hold the lock.
            if result is _Result.NOT_SUPPORTED or self._is_file_of_the_path(descriptor) or number == _MAX_TRIES:
                self._descriptor = descriptor
                return _Result.ACQUIRED
            os.close(descriptor)
        return _Result.TAKEN

    def release(self) -> None:
        "Does nothing if the lock is not held."
        if self._descriptor is None:
            return
        with _one_change_at_a_time:
            self._delete_and_close_the_file()
            self._paths_held_here.discard(self.path)

    def _delete_and_close_the_file(self) -> None:
        descriptor, self._descriptor = self._descriptor, None
        is_own_file = self._is_file_of_the_path(descriptor)
        # Windows can not delete an open file. If the next holder has opened it by now, it stays there and is his.
        # Everywhere else, the file has to go while it is locked, because it could belong to the next holder afterwards.
        if _ON_WINDOWS:
            os.close(descriptor)
        if is_own_file:
            with contextlib.suppress(OSError):
                _repeat_while_refused(self.path.unlink)
        if not _ON_WINDOWS:
            os.close(descriptor)

    def _create(self) -> int | None:
        "@return: None if the file exists"
        try:
            return os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o666)
        except FileExistsError:
            return None

    def _open_existing(self) -> tuple[int, bool]:
        "@return: The descriptor, and whether the file is open for writing"
        # Network drives lock only files that are open for writing, but the file can belong to another user.
        try:
            return os.open(self.path, os.O_RDWR), True
        except FileNotFoundError:
            raise
        except OSError:
            return os.open(self.path, os.O_RDONLY), False

    def _is_file_of_the_path(self, descriptor: int) -> bool:
        try:
            return os.path.samestat(os.fstat(descriptor), os.stat(self.path))
        except OSError:
            return False


def _try_to_lock(descriptor: int) -> _Result:
    "@raise OSError: Any other error, because the file can still be the lock of a run that works"
    try:
        if _ON_WINDOWS:
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            # Not lockf(): its locks do not stop another thread, and end when the process closes the file anywhere.
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if error.errno in _TAKEN:
            return _Result.TAKEN
        if error.errno in _NOT_SUPPORTED:
            return _Result.NOT_SUPPORTED
        if error.errno == errno.EBADF:
            # Network drives that know locks answer this for a file that is open only for reading.
            return _Result.OF_ANOTHER_USER
        raise
    return _Result.ACQUIRED
