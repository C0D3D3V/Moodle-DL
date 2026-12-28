"""
Which kind of failure an exception is, without reading its text. The front ends and the notifications have a sentence
for each kind.
"""

import errno
import sqlite3
import traceback
from dataclasses import dataclass
from enum import Enum, auto
from http import HTTPStatus
from pathlib import Path
from urllib.error import ContentTooShortError

import aiohttp
from requests.exceptions import RequestException

from moodle_dl.censoring import censor
from moodle_dl.downloader.errors import MissingCookiesError, OpenedOnlyOnceError, VideoDownloadError
from moodle_dl.moodle.error_answers import (
    CODES_FOR_THE_BROWSER,
    CODES_OF_A_REFUSED_LOGIN,
    CODES_OF_MAINTENANCE,
    MoodleErrorAnswer,
)
from moodle_dl.moodle.request_helper import BadStatusError, NoWebServiceError, RequestRejectedError
from moodle_dl.version import __version__

_PACKAGE_FOLDER = Path(__file__).parent
_LONGEST_ERROR_TEXT = 300
_FULL_DISK = (errno.ENOSPC, getattr(errno, 'EDQUOT', errno.ENOSPC))
_NOT_WRITABLE = (errno.EACCES, errno.EPERM, errno.EROFS)
_CODES_OF_REFUSED_FILES = frozenset({'noguest', 'nopermissions', 'requireloginerror'})


class DownloadFailureKind(Enum):
    TIMEOUT = auto()
    INTERRUPTED = auto()
    REFUSED = auto()
    MISSING = auto()
    SERVER = auto()
    WEB_PAGE = auto()
    VIDEO = auto()
    NEEDS_BROWSER_LOGIN = auto()
    ONCE_ONLY = auto()
    DISK_FULL = auto()
    NOT_WRITABLE = auto()
    LOGIN = auto()
    BROWSER = auto()
    MAINTENANCE = auto()
    OTHER = auto()


class RunFailureKind(Enum):
    LOGIN = auto()
    BROWSER = auto()
    CONNECTION = auto()
    MAINTENANCE = auto()
    APP_ACCESS = auto()
    DISK_FULL = auto()
    UNEXPECTED = auto()


@dataclass(frozen=True)
class DownloadFailure:
    kind: DownloadFailureKind
    # The HTTP status or the error code of Moodle, empty if there is none
    code: str = ''


def classify_failed_download(error: BaseException | None) -> DownloadFailure:
    kinds = DownloadFailureKind
    if isinstance(error, MoodleErrorAnswer):
        return _classify_error_answer(error)
    if isinstance(error, aiohttp.ClientResponseError):
        return _classify_status(error.status)
    for error_class, kind in (
        (MissingCookiesError, kinds.NEEDS_BROWSER_LOGIN),
        (OpenedOnlyOnceError, kinds.ONCE_ONLY),
        (VideoDownloadError, kinds.VIDEO),
        (TimeoutError, kinds.TIMEOUT),
        ((aiohttp.ClientConnectionError, aiohttp.ClientPayloadError), kinds.INTERRUPTED),
        ((ConnectionError, ContentTooShortError), kinds.INTERRUPTED),
    ):
        if isinstance(error, error_class):
            return DownloadFailure(kind)
    if _is_full_disk(error):
        return DownloadFailure(kinds.DISK_FULL)
    if isinstance(error, OSError) and error.errno in _NOT_WRITABLE:
        return DownloadFailure(kinds.NOT_WRITABLE)
    return DownloadFailure(kinds.OTHER)


def _classify_error_answer(error: MoodleErrorAnswer) -> DownloadFailure:
    kinds = DownloadFailureKind
    for codes, kind in (
        (CODES_OF_A_REFUSED_LOGIN, kinds.LOGIN),
        (CODES_FOR_THE_BROWSER, kinds.BROWSER),
        (CODES_OF_MAINTENANCE, kinds.MAINTENANCE),
        (_CODES_OF_REFUSED_FILES, kinds.REFUSED),
    ):
        if error.code in codes:
            return DownloadFailure(kind, error.code)
    if error.code == 'filenotfound':
        return DownloadFailure(kinds.MISSING)
    if error.can_pass_in_seconds:
        return DownloadFailure(kinds.SERVER, error.code)
    if error.status != HTTPStatus.OK:
        return _classify_status(error.status)
    return DownloadFailure(kinds.OTHER if error.code else kinds.WEB_PAGE)


def _classify_status(status: int) -> DownloadFailure:
    kinds = DownloadFailureKind
    if status in (HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.GATEWAY_TIMEOUT):
        return DownloadFailure(kinds.TIMEOUT)
    if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
        return DownloadFailure(kinds.REFUSED, str(status))
    if status == HTTPStatus.NOT_FOUND:
        return DownloadFailure(kinds.MISSING)
    if status >= HTTPStatus.INTERNAL_SERVER_ERROR or status == HTTPStatus.TOO_MANY_REQUESTS:
        return DownloadFailure(kinds.SERVER, str(status))
    return DownloadFailure(kinds.OTHER)


def classify_failed_run(error: BaseException) -> RunFailureKind:
    kinds = RunFailureKind
    if isinstance(error, NoWebServiceError):
        return kinds.APP_ACCESS
    if isinstance(error, BadStatusError):
        if error.status == HTTPStatus.SERVICE_UNAVAILABLE:
            return kinds.MAINTENANCE
        return kinds.CONNECTION if error.status >= HTTPStatus.INTERNAL_SERVER_ERROR else kinds.APP_ACCESS
    # It comes from the answer of a server, so it can have any type.
    code = str(error.error_code) if isinstance(error, RequestRejectedError) else ''
    for codes, kind in (
        (CODES_OF_A_REFUSED_LOGIN, kinds.LOGIN),
        (CODES_FOR_THE_BROWSER, kinds.BROWSER),
        (CODES_OF_MAINTENANCE, kinds.MAINTENANCE),
    ):
        if code in codes:
            return kind
    if isinstance(error, (ConnectionError, TimeoutError, RequestException, aiohttp.ClientError)):
        return kinds.CONNECTION
    return kinds.DISK_FULL if _is_full_disk(error) else kinds.UNEXPECTED


def _is_full_disk(error: BaseException | None) -> bool:
    if isinstance(error, sqlite3.Error):
        # The lower byte is the kind of the error.
        return (getattr(error, 'sqlite_errorcode', None) or 0) & 0xFF == sqlite3.SQLITE_FULL
    return isinstance(error, OSError) and error.errno in _FULL_DISK


def describe_for_a_bug_report(error: BaseException) -> str:
    "One line in English with the place in the code. Without secrets, and without the folder of the installation."
    text = censor(' '.join(str(error).split()))
    if len(text) > _LONGEST_ERROR_TEXT:
        text = text[:_LONGEST_ERROR_TEXT] + '...'
    place = ''
    for frame in traceback.extract_tb(error.__traceback__):
        path = Path(frame.filename)
        if path.is_relative_to(_PACKAGE_FOLDER):
            place = f' in {path.relative_to(_PACKAGE_FOLDER).as_posix()}, line {frame.lineno}'
    return f'Moodle-DL {__version__}: {type(error).__name__} {text}'.rstrip() + place
