"""
config.json on the disk. The window, the command line and an editor can have it open at the same time. The programs save
one after another (ConfigFile.reserved_for_a_save()), but an editor knows nothing of that.
"""

import contextlib
import errno
import json
import logging
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from moodle_dl.config_migrations import move_flat_notification_keys
from moodle_dl.file_lock import FileLock, LeftoverFile
from moodle_dl.private_file import create_private_file, replace_private_file

_ON_WINDOWS = os.name == 'nt'
# A save takes some milliseconds.
_LONGEST_WAIT_SECONDS = 5
_SECONDS_BETWEEN_TRIES = 0.01
# Windows also refuses a file that is just being deleted, in the same way as one in a write protected folder.
_LONGEST_REFUSAL_SECONDS = 1 if _ON_WINDOWS else 0
# An editor, or a program that can only write over the file, can be in the middle of it.
_MAX_READS = 5
_SECONDS_BETWEEN_READS = 0.05


class UnreadableConfigError(OSError):
    "The file is there, but it is damaged or can not be opened. The message has none of its content."


@dataclass(frozen=True)
class FoundConfig:
    # None if there is no file, or if it is unreadable
    content: bytes | None = field(repr=False)
    settings: dict[str, Any] = field(repr=False)
    is_unreadable: bool = False


class ConfigFile:
    def __init__(self, path: Path):
        self.path = path

    def is_present(self) -> bool:
        return self.path.is_file()

    def read(self) -> FoundConfig:
        """
        @raise FileNotFoundError: There is none
        @raise UnreadableConfigError: Also after some tries
        """
        for _ in range(_MAX_READS - 1):
            try:
                return self._read_once()
            except FileNotFoundError:
                raise
            except OSError:
                if not _ON_WINDOWS:
                    break
            except (ValueError, RecursionError):
                pass
            time.sleep(_SECONDS_BETWEEN_READS)
        try:
            return self._read_once()
        except FileNotFoundError:
            raise
        except (OSError, ValueError, RecursionError) as error:
            raise UnreadableConfigError(f'Configuration could not be loaded from {self.path}\n{error!s}') from error

    def _read_once(self) -> FoundConfig:
        content = self.path.read_bytes()
        settings = json.loads(content.decode('utf-8'))
        if not isinstance(settings, dict):
            raise ValueError('The file must contain a JSON object.')
        move_flat_notification_keys(settings)
        return FoundConfig(content, settings)

    @contextlib.contextmanager
    def reserved_for_a_save(self) -> Iterator[None]:
        """
        No other Moodle-DL saves in this block. Where no lock is possible, for example because Docker mounts only the
        file into a write protected folder, the block runs without one.
        @raise OSError: Another program saves for too long.
        """
        lock = FileLock(Path(os.path.realpath(self.path) + '.lock'))
        self._wait_for(lock)
        try:
            yield
        finally:
            lock.release()

    def _wait_for(self, lock: FileLock) -> None:
        "Returns with the lock, or without it if there can be none."
        start = time.monotonic()
        refused_since: float | None = None
        first_leftover: LeftoverFile | None = None
        while True:
            now = time.monotonic()
            try:
                if lock.try_acquire():
                    return
                refused_since = None
            except OSError as error:
                refused_since = now if refused_since is None else refused_since
                if not isinstance(error, PermissionError) or now - refused_since >= _LONGEST_REFUSAL_SECONDS:
                    logging.debug('config.json is saved without a lock: %s', error)
                    return
            first_leftover = first_leftover or lock.leftover
            if now - start >= _LONGEST_WAIT_SECONDS:
                break
            time.sleep(_SECONDS_BETWEEN_TRIES)

        if lock.leftover is not None:
            # This drive knows no locks, so the file of a program that was killed would stay for ever.
            if lock.leftover == first_leftover:
                _remove(lock.leftover)
        elif not lock.is_of_another_user:
            raise OSError(errno.EBUSY, os.strerror(errno.EBUSY), str(lock.path))
        logging.debug('config.json is saved without a lock, because nobody knows whether %s is in use', lock.path)

    def replace(self, content: bytes) -> None:
        "After an OSError the file has its old content."
        replace_private_file(self.path, content)

    def keep_copy(self) -> Path | None:
        "@return: None if there is nothing to copy or a copy already has the same content."
        if not self.is_present():
            return None
        content = self.path.read_bytes()
        copy_path = Path(f'{self.path}.broken')
        number = 1
        while copy_path.exists():
            # A copy that belongs to somebody else can be unreadable.
            with contextlib.suppress(OSError):
                if copy_path.read_bytes() == content:
                    copy_path.chmod(0o600)
                    return None
            number += 1
            copy_path = Path(f'{self.path}.broken{number}')
        create_private_file(copy_path, content)
        return copy_path


def _remove(leftover: LeftoverFile) -> None:
    try:
        leftover.remove()
    except OSError as error:
        logging.debug('%s could not be removed: %s', leftover.path, error)
