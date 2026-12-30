"""
Which yt-dlp a package uses: the included one, or a newer one that the user has installed in the window. It is imported
from its wheels, so nothing is unpacked, and each start can compare the checksums.

A package calls use_part_for_videos() before anything imports yt_dlp, so nothing of that may be imported here. An
installation with pip or Docker never uses the folder.
"""

import contextlib
import hashlib
import importlib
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
_MODULES = ('yt_dlp', 'yt_dlp_ejs')
# Everything of yt-dlp that a start needs. The window loads the rest of Moodle-DL later, but nothing more of yt-dlp.
_LOADED_AT_THE_START = (*_MODULES, 'moodle_dl.main')
# The start of this process could not load it.
_failed_update = None
_error_of_the_update = ''
_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')


@dataclass(frozen=True)
class InstalledUpdate:
    version: str
    # In the folder of the updates
    folder: str
    # The SHA-256 of each wheel by its name
    checksums: dict[str, str]
    # The trial has proven nothing for another one.
    version_of_moodle_dl: str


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
        chosen = os.environ.get('XDG_DATA_HOME', '')
        # A relative path counts as not set, says the XDG Base Directory Specification.
        folder = (Path(chosen) if os.path.isabs(chosen) else home / '.local' / 'share') / 'moodle-dl'
    return folder / _FOLDER_NAME


def use_part_for_videos() -> None:
    "The newer one of the included and the installed one. The process that tries an update uses only that one."
    if TRY_UPDATE_OPTION in sys.argv:
        folder = Path(sys.argv[sys.argv.index(TRY_UPDATE_OPTION) + 1])
        sys.path[:0] = [str(wheel) for wheel in sorted(folder.glob('*.whl'))]
        return
    update = None
    # The log is not ready yet, see log_unusable_update().
    with contextlib.suppress(Exception):
        update = find_usable_update()
    if update is not None:
        _load_or_forget(update)


def _load_or_forget(update: InstalledUpdate) -> None:
    """
    Afterwards the included part can still be loaded, so an update never stops the program from starting. For this,
    Moodle-DL is loaded here too, and once more if the update fails.
    """
    global _error_of_the_update, _failed_update
    loaded_before = set(sys.modules)
    folder = folder_of_updates()
    wheels = [str(folder / update.folder / name) for name in update.checksums]
    sys.path[:0] = wheels
    try:
        for name in _LOADED_AT_THE_START:
            importlib.import_module(name)
        check_version(update.version)
    except KeyboardInterrupt:
        raise
    except BaseException as error:
        sys.path[:] = [path for path in sys.path if path not in wheels]
        for name in set(sys.modules) - loaded_before:
            if name.partition('.')[0] in (*_MODULES, 'moodle_dl'):
                del sys.modules[name]
        _failed_update = update
        with contextlib.suppress(Exception):
            # Another window can have installed a newer one meanwhile.
            if load_installed_update() == update:
                (folder / INSTALLED_FILE).unlink()
        _error_of_the_update = f'yt-dlp {update.version} can not be loaded, {type(error).__name__}'
        # The update can have an error of its own that can not be described.
        with contextlib.suppress(BaseException):
            _error_of_the_update += f': {error}'


def check_version(expected: str) -> None:
    "Raises ValueError if this process uses another one."
    if version_numbers(version_in_use()) != version_numbers(expected):
        raise ValueError(f'its version is {version_in_use()}, not {expected}')


def log_unusable_update() -> None:
    reason = _error_of_the_update
    if not reason:
        try:
            find_usable_update()
        except Exception as error:
            reason = f'{type(error).__name__}: {error}'
    if reason:
        logging.info('The update for videos is not used: %s', reason)


def version_in_use() -> str:
    "Without an import of yt_dlp. Empty if a copy without its metadata is installed."
    try:
        return metadata.version('yt-dlp') or ''
    except metadata.PackageNotFoundError:
        return ''


def version_that_failed_at_the_start() -> str:
    return _failed_update.version if _failed_update else ''


def find_usable_update() -> InstalledUpdate | None:
    """
    Raises OSError or ValueError if it is damaged, or if somebody else could have changed it. Windows is not asked who
    may write there, and neither are access lists nor the folders above it.
    @return: None if there is none, if this process could not load it, or if the part that it uses is at least as new
    """
    update = load_installed_update()
    if (
        update is None
        or update == _failed_update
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
    is_complete = tuple(sorted(name.partition('-')[0] for name in update.checksums)) == _MODULES
    if not is_complete or not all(isinstance(text, str) for text in texts) or not all(map(_NAME.fullmatch, names)):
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
