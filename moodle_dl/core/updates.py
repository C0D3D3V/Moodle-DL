"""
Updates of Moodle-DL and of its part for videos, which is yt-dlp. Moodle-DL itself is only looked for. An update for
videos comes from PyPI, runs in a trial, and is used from the next start on, see part_for_videos.py.

The requests say nothing about the user: no version, no system, no cookies and nothing of config.json.
"""

import asyncio
import contextlib
import hashlib
import io
import json
import logging
import operator
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import Any

import aiohttp

from moodle_dl.error_text import describe_error
from moodle_dl.packaged_program import TRY_UPDATE_OPTION, is_packaged
from moodle_dl.part_for_videos import (
    INSTALLED_FILE,
    InstalledUpdate,
    check_that_it_is_private,
    describe_installed_update,
    find_usable_update,
    folder_of_updates,
    load_installed_update,
    version_in_use,
    version_numbers,
)
from moodle_dl.private_file import create_private_file, replace_private_file
from moodle_dl.utils import SslHelper
from moodle_dl.version import __version__

PAGE_OF_THE_RELEASE = 'https://github.com/C0D3D3V/Moodle-DL/releases/tag/{}'
_LATEST_RELEASE = 'https://api.github.com/repos/C0D3D3V/Moodle-DL/releases/latest'
_INDEX = 'https://pypi.org/simple'
_FILES_OF_THE_INDEX = 'https://files.pythonhosted.org/'
_PACKAGE_FOR_THIS_SYSTEM = {
    'win32': 'Moodle-DL-Windows-Setup.exe',
    'darwin': 'Moodle-DL-macOS.dmg',
    'linux': 'Moodle-DL-Linux-x86_64.AppImage',
}

_LARGEST_ANSWER_BYTES = 50_000_000
_TIMEOUT = aiohttp.ClientTimeout(total=300, sock_connect=30, sock_read=30)
LIMIT_SECONDS_OF_THE_TRIAL = 180
_POLL_SECONDS = 0.05
_LONGEST_REASON = 2000
_LARGEST_METADATA_BYTES = 10_000_000
# A window that is open for long still loads parts of an older one.
_SECONDS_UNTIL_A_LEFTOVER = 30 * 24 * 60 * 60

_SCRIPTS_OF_YT_DLP = re.compile(r'''Requires-Dist: yt[-_]dlp[-_]ejs ?\(?==([\d.]+)\)? ?; ?extra == ['"]default['"]''')
_CONDITION = re.compile(r'(>=|<=|!=|==|>|<)\s*(\d+(?:\.\d+)*)')
_COMPARE = {
    '>=': operator.ge,
    '<=': operator.le,
    '!=': operator.ne,
    '==': operator.eq,
    '>': operator.gt,
    '<': operator.lt,
}


class UpdateProblem(Enum):
    NOT_REACHED = auto()
    # The checksum is wrong, or it is not what PyPI has announced.
    DAMAGED = auto()
    NOT_SAVED = auto()
    DOES_NOT_WORK = auto()


class UpdateError(Exception):
    "The update was not installed, and nothing was changed."

    def __init__(self, problem: UpdateProblem, details: str, version: str = '') -> None:
        super().__init__(details)
        self.problem = problem
        # Of the update, if it is known by then
        self.version = version


@dataclass(frozen=True)
class NewProgram:
    # Also the tag of the release
    version: str
    # What to download for this system. Empty outside of a package
    file_name: str


@dataclass(frozen=True)
class Wheel:
    version: str
    name: str
    url: str
    sha256: str


def installed_version_for_videos() -> str:
    "The newer one of the part that runs and the one that the next start uses"
    versions = [version_in_use()]
    with contextlib.suppress(Exception):
        if (update := find_usable_update()) is not None:
            versions.append(update.version)
    return max(versions, key=version_numbers)


async def fetch_new_program() -> NewProgram | None:
    """
    Asks GitHub. Raises UpdateError if there is no answer.
    @return: None if there is nothing newer, or no file for this system yet, because it is built after the release
    """
    async with _open_session() as session:
        release = _parse_json(await _fetch(session, _LATEST_RELEASE))
    version = str(release.get('tag_name') or '')
    is_trial_version = bool(release.get('prerelease') or release.get('draft'))
    if is_trial_version or version_numbers(version) <= version_numbers(__version__):
        return None
    if not is_packaged():
        return NewProgram(version, '')
    wanted = _PACKAGE_FOR_THIS_SYSTEM.get(sys.platform)
    assets = release.get('assets')
    names = [asset.get('name') for asset in assets if isinstance(asset, dict)] if isinstance(assets, list) else []
    return NewProgram(version, wanted) if wanted in names else None


async def fetch_new_version_for_videos() -> str | None:
    "Asks PyPI. Raises UpdateError if there is no answer. @return: None if there is nothing newer"
    async with _open_session() as session:
        wheel = await _find_newer_yt_dlp(session)
    return wheel.version if wheel else None


async def install_update_for_videos() -> str | None:
    """
    Looks for the newest one, downloads it, tries it, and lets the next start use it. Raises UpdateError.
    @return: Its version, or None if there is nothing newer
    """
    if not is_packaged():
        raise UpdateError(UpdateProblem.DOES_NOT_WORK, 'Only a package uses an update for videos')
    version = ''
    try:
        async with _open_session() as session:
            yt_dlp = await _find_newer_yt_dlp(session)
            if yt_dlp is None:
                return None
            version = yt_dlp.version
            contents = await _fetch_with_scripts(session, yt_dlp)
        await _install(version, contents)
    except OSError as error:
        raise UpdateError(UpdateProblem.NOT_SAVED, describe_error(error), version) from error
    except UpdateError as error:
        error.version = version
        raise
    logging.info('The update for videos is installed: yt-dlp %s', version)
    return version


async def _fetch_with_scripts(session: aiohttp.ClientSession, yt_dlp: Wheel) -> dict[str, bytes]:
    "@return: The content of both wheels by their names"
    contents = {yt_dlp.name: await _fetch_wheel(session, yt_dlp)}
    version_of_scripts = _find_version_of_scripts(contents[yt_dlp.name])
    for wheel in await _fetch_wheels(session, 'yt-dlp-ejs'):
        if version_numbers(wheel.version) == version_numbers(version_of_scripts):
            contents[wheel.name] = await _fetch_wheel(session, wheel)
            return contents
    raise UpdateError(UpdateProblem.DOES_NOT_WORK, f'There is no yt-dlp-ejs {version_of_scripts}')


async def _install(version: str, contents: dict[str, bytes]) -> None:
    for name, content in contents.items():
        _check_modules(name, content)
    folder = _create_folder(version)
    is_installed = False
    try:
        for name, content in contents.items():
            create_private_file(folder / name, content)
        await _try_out(folder)
        checksums = {name: hashlib.sha256(content).hexdigest() for name, content in contents.items()}
        _use_from_the_next_start(InstalledUpdate(version, folder.name, checksums, __version__))
        is_installed = True
    finally:
        if not is_installed:
            shutil.rmtree(folder, ignore_errors=True)


def _open_session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(ssl=SslHelper.get_ssl_context(False, False, False)),
        cookie_jar=aiohttp.DummyCookieJar(),
        headers={'User-Agent': 'Moodle-DL'},
        timeout=_TIMEOUT,
    )


async def _fetch(session: aiohttp.ClientSession, url: str, accept: str = '*/*') -> bytes:
    "Never follows a redirect, so the answer comes from the host in the address."
    try:
        async with session.get(url, headers={'Accept': accept}, allow_redirects=False) as response:
            if response.status != 200:
                raise UpdateError(UpdateProblem.NOT_REACHED, f'{url} answered with the status {response.status}')
            content = bytearray()
            async for part in response.content.iter_chunked(1 << 16):
                content += part
                if len(content) > _LARGEST_ANSWER_BYTES:
                    raise UpdateError(UpdateProblem.DAMAGED, f'{url} answered with too much')
            return bytes(content)
    except (aiohttp.ClientError, TimeoutError, OSError) as error:
        raise UpdateError(UpdateProblem.NOT_REACHED, f'{url}: {describe_error(error)}') from error


def _parse_json(content: bytes) -> dict[str, Any]:
    try:
        answer = json.loads(content)
    except (ValueError, RecursionError):
        answer = None
    if not isinstance(answer, dict):
        raise UpdateError(UpdateProblem.NOT_REACHED, 'The answer was damaged')
    return answer


async def _find_newer_yt_dlp(session: aiohttp.ClientSession) -> Wheel | None:
    wheels = await _fetch_wheels(session, 'yt-dlp')
    newest = max(wheels, key=lambda wheel: version_numbers(wheel.version), default=None)
    installed = version_numbers(installed_version_for_videos())
    return newest if newest and version_numbers(newest.version) > installed else None


async def _fetch_wheels(session: aiohttp.ClientSession, project: str) -> list[Wheel]:
    "All finished versions that fit this Python and hold no compiled code"
    index = _parse_json(await _fetch(session, f'{_INDEX}/{project}/', 'application/vnd.pypi.simple.v1+json'))
    name = re.compile(rf'{project.replace("-", "_")}-([\d.]+)-py3-none-any\.whl')
    files = index.get('files')
    wheels = []
    for file in files if isinstance(files, list) else []:
        try:
            match = name.fullmatch(file['filename'])
            is_usable = match and not file.get('yanked') and _fits_this_python(file.get('requires-python') or '')
            if is_usable and version_numbers(match[1]) and file['url'].startswith(_FILES_OF_THE_INDEX):
                wheels.append(Wheel(match[1], match[0], file['url'], file['hashes']['sha256']))
        except (KeyError, TypeError, AttributeError, ValueError):
            logging.debug('An entry of the index of %s is damaged', project)
    return wheels


def _fits_this_python(conditions: str) -> bool:
    for condition in filter(None, map(str.strip, conditions.split(','))):
        match = _CONDITION.fullmatch(condition)
        if match is None:
            logging.info('A version for videos is left out, its condition for Python is unknown: %s', condition)
            return False
        wanted = tuple(map(int, match[2].split('.')))
        if not _COMPARE[match[1]](sys.version_info[: len(wanted)], wanted):
            return False
    return True


async def _fetch_wheel(session: aiohttp.ClientSession, wheel: Wheel) -> bytes:
    content = await _fetch(session, wheel.url)
    if hashlib.sha256(content).hexdigest() != wheel.sha256:
        raise UpdateError(UpdateProblem.DAMAGED, f'The checksum of {wheel.name} is wrong')
    return content


def _find_version_of_scripts(wheel_of_yt_dlp: bytes) -> str:
    "yt-dlp accepts exactly one version of its scripts for YouTube."
    with _open_wheel(wheel_of_yt_dlp) as wheel:
        for name in wheel.namelist():
            if name.endswith('.dist-info/METADATA'):
                metadata = _read_metadata(wheel, name)
                match = _SCRIPTS_OF_YT_DLP.search(metadata.decode(errors='replace'))
                if match:
                    return match[1]
    raise UpdateError(UpdateProblem.DOES_NOT_WORK, 'yt-dlp does not name its scripts for YouTube')


def _read_metadata(wheel: zipfile.ZipFile, name: str) -> bytes:
    "Raises UpdateError"
    if wheel.getinfo(name).file_size > _LARGEST_METADATA_BYTES:
        raise UpdateError(UpdateProblem.DOES_NOT_WORK, f'{name} is too large')
    try:
        return wheel.read(name)
    # What zipfile raises for a damaged or unusual file
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError) as error:
        raise UpdateError(UpdateProblem.DOES_NOT_WORK, describe_error(error)) from error


def _check_modules(name: str, content: bytes) -> None:
    "The wheel is imported before everything else, so no module in it may take the place of another one."
    module = name.partition('-')[0]
    with _open_wheel(content) as wheel:
        top_names = {path.partition('/')[0] for path in wheel.namelist()}
    unexpected = {top for top in top_names if top != module and not top.endswith(('.dist-info', '.data'))}
    if unexpected or module not in top_names:
        raise UpdateError(UpdateProblem.DOES_NOT_WORK, f'{name} holds {", ".join(sorted(top_names))}')


def _open_wheel(content: bytes) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as error:
        raise UpdateError(UpdateProblem.DOES_NOT_WORK, describe_error(error)) from error


def _create_folder(version: str) -> Path:
    "An update never writes over the files that a run may still use."
    parent = folder_of_updates()
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    check_that_it_is_private(parent)
    return Path(tempfile.mkdtemp(prefix=f'{version}-', dir=parent))


def _use_from_the_next_start(update: InstalledUpdate) -> None:
    parent = folder_of_updates()
    kept = {update.folder}
    with contextlib.suppress(OSError, ValueError):
        if (previous := load_installed_update()) is not None:
            kept.add(previous.folder)
    replace_private_file(parent / INSTALLED_FILE, describe_installed_update(update))
    _delete_leftovers(parent, kept)


def _delete_leftovers(parent: Path, kept: set[str]) -> None:
    "Never fails, because the update is already installed."
    with contextlib.suppress(OSError):
        for folder in parent.iterdir():
            is_leftover = time.time() - folder.stat().st_mtime > _SECONDS_UNTIL_A_LEFTOVER
            if folder.is_dir() and folder.name not in kept and is_leftover:
                shutil.rmtree(folder, ignore_errors=True)


def _trial_command(folder: Path) -> list[str]:
    # The program of the window shows a dialog after an error and waits.
    program = Path(sys.executable).with_name('moodle-dl').with_suffix(Path(sys.executable).suffix)
    return [str(program), TRY_UPDATE_OPTION, str(folder)]


async def _try_out(folder: Path) -> None:
    "In a second process, because the old part is already loaded in this one."
    # Not a pipe: a process that still runs would keep it open.
    with tempfile.TemporaryFile() as output:
        # With the environment of this program, because the trial needs the libraries of the package.
        try:
            process = subprocess.Popen(
                _trial_command(folder),
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except OSError as error:
            raise UpdateError(UpdateProblem.DOES_NOT_WORK, describe_error(error)) from error
        try:
            # Not with asyncio.subprocess, which the event loop of Moodle-DL does not have on Windows.
            deadline = time.monotonic() + LIMIT_SECONDS_OF_THE_TRIAL
            while process.poll() is None and time.monotonic() < deadline:
                await asyncio.sleep(_POLL_SECONDS)
            status = process.poll()
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
        if status == 0:
            return
        output.seek(0)
        reason = output.read().decode(errors='replace').strip()[-_LONGEST_REASON:]
    logging.warning('The update for videos in %s does not work, status %s: %s', folder.name, status, reason)
    raise UpdateError(UpdateProblem.DOES_NOT_WORK, reason)
