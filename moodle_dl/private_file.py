"""Files with tokens and passwords: private, and replaced in one step wherever the system allows it."""

import contextlib
import errno
import logging
import os
import shutil
import threading
from pathlib import Path

_FOLDER_IS_READ_ONLY = (errno.EACCES, errno.EPERM, errno.EROFS)
# The name of the file beside it belongs to the process, so that the next run in a container removes a leftover.
_one_at_a_time = threading.Lock()
_CAN_NOT_SYNC = (errno.EINVAL, errno.ENOSYS, errno.ENOTSUP)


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
    Docker mounts only this file, it is written over.
    """
    with _one_at_a_time:
        _replace(Path(os.path.realpath(path)), content)


def _replace(path: Path, content: bytes) -> None:
    old_content = None
    if path.exists():
        # Also finds out whether the user may change it, because a write protected file can be replaced.
        with open(path, 'r+b') as file:
            old_content = file.read()

    beside = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    is_replaced = False
    try:
        beside.unlink(missing_ok=True)
        create_private_file(beside, content)
        if old_content is None:
            os.replace(beside, path)
            is_replaced = True
        else:
            is_replaced = _try_to_replace(path, beside)
    except OSError as error:
        if old_content is None or error.errno not in _FOLDER_IS_READ_ONLY:
            raise
    finally:
        _delete(beside)
    if not is_replaced:
        _write_over(path, content, old_content)


def _try_to_replace(path: Path, beside: Path) -> bool:
    "@return: False if the file has to stay the same one."
    try:
        before = path.stat()
        if before.st_nlink > 1:
            return False
        copy_rights(path, beside)
        os.replace(beside, path)
    except OSError:
        return False
    return True


def copy_rights(source: Path, target: Path) -> None:
    "Also the owner. The target has to be private before, and usually stays so after an OSError."
    before, after = source.stat(), target.stat()
    if (before.st_uid, before.st_gid) != (after.st_uid, after.st_gid):
        # Before the rights, otherwise another group could read the file.
        os.chown(target, before.st_uid, before.st_gid)
    shutil.copystat(source, target)
    os.utime(target)


def _delete(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        logging.warning('%s could not be deleted. It contains your settings: %s', path, error)


def _write_over(path: Path, content: bytes, old_content: bytes) -> None:
    try:
        _overwrite(path, content)
    except OSError:
        # The file is never emptied first, so it usually still has the room for its old content.
        with contextlib.suppress(OSError):
            _overwrite(path, old_content)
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
