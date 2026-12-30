"""
Which yt-dlp a package uses: the included one, or a newer one that the user has installed in the window. It is imported
from its wheels, so nothing is unpacked, and each start can compare the checksums.

A package calls use_part_for_videos() before anything imports yt_dlp, so nothing of that may be imported here. An
installation with pip or Docker never uses the folder.
"""

import contextlib
import hashlib
import json
import logging
import os
import re
import stat
import sys
from dataclasses import asdict, dataclass
from importlib import metadata
from pathlib import Path

from moodle_dl.packaged_program import TRY_UPDATE_OPTION
from moodle_dl.version import __version__

INSTALLED_FILE = 'installed.json'
_FOLDER_NAME = 'update-for-videos'
_FINISHED_VERSION = re.compile(r'\d{1,9}(\.\d{1,9}){1,4}')
_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')


@dataclass(frozen=True)
class InstalledUpdate:
    version: str
    # In the folder of the updates
    folder: str
    # The SHA-256 of each wheel by its name
    checksums: dict[str, str]
    # The trial has proven nothing for another one.
    version_of_moodle_dl: str = __version__


def version_numbers(version: str) -> tuple[int, ...]:
    "For comparing. Empty, and so the oldest, for a trial version and for what is no version."
    return tuple(map(int, version.split('.'))) if _FINISHED_VERSION.fullmatch(version) else ()


def folder_of_updates() -> Path:
    home = Path(os.path.expanduser('~'))
    if sys.platform == 'win32':
        folder = Path(os.environ.get('LOCALAPPDATA') or home / 'AppData' / 'Local') / 'Moodle-DL'
    elif sys.platform == 'darwin':
        folder = home / 'Library' / 'Application Support' / 'Moodle-DL'
    else:
        folder = Path(os.environ.get('XDG_DATA_HOME') or home / '.local' / 'share') / 'moodle-dl'
    return folder / _FOLDER_NAME


def use_part_for_videos() -> None:
    "The newer one of the included and the installed one. The process that tries an update uses only that one."
    if TRY_UPDATE_OPTION in sys.argv:
        folder = Path(sys.argv[sys.argv.index(TRY_UPDATE_OPTION) + 1])
        sys.path[:0] = [str(wheel) for wheel in sorted(folder.glob('*.whl'))]
        return
    update = None
    # The log is not ready yet, see log_unusable_update().
    with contextlib.suppress(OSError, ValueError):
        update = find_usable_update()
    if update is not None:
        sys.path[:0] = [str(folder_of_updates() / update.folder / name) for name in update.checksums]


def log_unusable_update() -> None:
    try:
        find_usable_update()
    except (OSError, ValueError) as error:
        logging.info('The update for videos is not used: %s', error)


def version_in_use() -> str:
    "Without an import of yt_dlp"
    return metadata.version('yt-dlp')


def find_usable_update() -> InstalledUpdate | None:
    """
    Raises OSError or ValueError if it is damaged, or if somebody else could have changed it.
    @return: None if there is none, or if the part that this process uses is at least as new
    """
    update = load_installed_update()
    if (
        update is None
        or update.version_of_moodle_dl != __version__
        or version_numbers(update.version) <= version_numbers(version_in_use())
    ):
        return None
    _check_files(update)
    return update


def load_installed_update() -> InstalledUpdate | None:
    "Raises OSError or ValueError like find_usable_update()."
    folder = folder_of_updates()
    if not (folder / INSTALLED_FILE).exists():
        return None
    check_that_it_is_private(folder)
    check_that_it_is_private(folder / INSTALLED_FILE)
    saved = json.loads((folder / INSTALLED_FILE).read_text(encoding='utf-8'))
    try:
        update = InstalledUpdate(**saved)
        texts = [update.version, update.folder, update.version_of_moodle_dl, *update.checksums.values()]
        names = [update.folder, *update.checksums]
    except (TypeError, AttributeError):
        raise ValueError(f'{INSTALLED_FILE} is damaged') from None
    if not all(isinstance(text, str) for text in texts) or not all(map(_NAME.fullmatch, names)):
        raise ValueError(f'{INSTALLED_FILE} is damaged')
    return update


def describe_installed_update(update: InstalledUpdate) -> bytes:
    return json.dumps(asdict(update), indent=4).encode()


def check_that_it_is_private(path: Path) -> None:
    "What lies there will run. On Windows the folder has the rights of the profile of the user."
    if sys.platform == 'win32':
        return
    state = os.lstat(path)
    is_link = stat.S_ISLNK(state.st_mode)
    if is_link or state.st_uid != os.geteuid() or state.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise PermissionError(f'{path} does not belong only to you')


def _check_files(update: InstalledUpdate) -> None:
    folder = folder_of_updates() / update.folder
    check_that_it_is_private(folder)
    for name, checksum in update.checksums.items():
        check_that_it_is_private(folder / name)
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != checksum:
            raise ValueError(f'{name} has changed')
