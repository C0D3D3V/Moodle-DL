"""Files with tokens and passwords: only the owner can read them, and a failed write never damages them."""

import errno
import os
import shutil
from pathlib import Path

_FOLDER_IS_READ_ONLY = (errno.EACCES, errno.EPERM, errno.EROFS)
_CAN_NOT_SYNC = (errno.EINVAL, errno.ENOSYS, errno.ENOTSUP)


class DamagedFileError(OSError):
    "The file has neither the old nor the new content. The text says where the new one lies."


def create_private_file(path: Path, content: bytes) -> None:
    "Raises FileExistsError if the path is taken. After any other error there is no file."
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, 'wb') as file:
            _write_to_disk(file, content)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def replace_private_file(path: Path, content: bytes) -> None:
    """
    After an OSError the file has its old content. The new content is first written completely beside the file and then
    takes its place in one step. The file keeps its rights and its owner. If it can not be replaced, for example because
    Docker mounts only this file, it is written over, and the complete one stays beside it until that is done.
    """
    path = Path(os.path.realpath(path))
    old_content = None
    if path.exists():
        # Also finds out whether the user may change it, because a write protected file can be replaced.
        with open(path, 'r+b') as file:
            old_content = file.read()

    beside = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    try:
        beside.unlink(missing_ok=True)
        create_private_file(beside, content)
    except OSError as error:
        if old_content is None or error.errno not in _FOLDER_IS_READ_ONLY:
            raise
        _write_over(path, content, old_content, None)
        return
    try:
        if old_content is None:
            os.replace(beside, path)
        elif not _is_replaced(path, beside):
            _write_over(path, content, old_content, beside)
    except DamagedFileError:
        raise
    except OSError:
        beside.unlink(missing_ok=True)
        raise
    beside.unlink(missing_ok=True)


def _is_replaced(path: Path, beside: Path) -> bool:
    "@return: False if the file has to stay the same one."
    try:
        before = path.stat()
        if before.st_nlink > 1:
            return False
        shutil.copystat(path, beside)
        os.utime(beside)
        after = beside.stat()
        if (before.st_uid, before.st_gid) != (after.st_uid, after.st_gid):
            os.chown(beside, before.st_uid, before.st_gid)
        os.replace(beside, path)
    except OSError:
        return False
    return True


def _write_over(path: Path, content: bytes, old_content: bytes, beside: Path | None) -> None:
    try:
        _overwrite(path, content)
    except OSError as error:
        try:
            # The file is never emptied first, so it usually still has the room for its old content.
            _overwrite(path, old_content)
        except OSError:
            place = f' All settings are in {beside}.' if beside else ''
            raise DamagedFileError(error.errno, f'{error.strerror}. {path} is damaged now.{place}') from error
        raise


def _overwrite(path: Path, content: bytes) -> None:
    with open(path, 'r+b') as file:
        _write_to_disk(file, content)


def _write_to_disk(file, content: bytes) -> None:
    file.write(content)
    file.flush()
    file.truncate()
    try:
        # Some file systems notice only now that the disk is full.
        os.fsync(file.fileno())
    except OSError as error:
        if error.errno not in _CAN_NOT_SYNC:
            raise
