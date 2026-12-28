"""The kind of a failure comes from the type and the codes of an exception, never from its text."""

import errno
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from urllib.error import ContentTooShortError

import aiohttp
import pytest

import moodle_dl
from moodle_dl.censoring import register_secret
from moodle_dl.downloader.errors import MissingCookiesError, OpenedOnlyOnceError, VideoDownloadError
from moodle_dl.failures import (
    DownloadFailure,
    DownloadFailureKind,
    RunFailureKind,
    classify_failed_download,
    classify_failed_run,
    describe_for_a_bug_report,
)
from moodle_dl.moodle.error_answers import MoodleErrorAnswer
from moodle_dl.moodle.request_helper import BadStatusError, NoWebServiceError, RequestHelper, RequestRejectedError
from moodle_dl.utils import SslHelper


def http_error(status: int) -> aiohttp.ClientResponseError:
    return aiohttp.ClientResponseError(SimpleNamespace(real_url='http://moodle.invalid'), (), status=status)


def full_database() -> sqlite3.Error:
    error = sqlite3.OperationalError('any text')
    error.sqlite_errorcode = sqlite3.SQLITE_FULL
    return error


@pytest.mark.parametrize(
    ('error', 'kind', 'code'),
    [
        (TimeoutError(), 'TIMEOUT', ''),
        (aiohttp.ServerTimeoutError(), 'TIMEOUT', ''),
        (http_error(504), 'TIMEOUT', ''),
        (aiohttp.ServerDisconnectedError(), 'INTERRUPTED', ''),
        (aiohttp.ClientPayloadError(), 'INTERRUPTED', ''),
        (ConnectionResetError(), 'INTERRUPTED', ''),
        (ContentTooShortError('short', b''), 'INTERRUPTED', ''),
        (http_error(403), 'REFUSED', '403'),
        (http_error(404), 'MISSING', ''),
        (http_error(500), 'SERVER', '500'),
        (http_error(429), 'SERVER', '429'),
        (http_error(418), 'OTHER', ''),
        (MissingCookiesError(), 'NEEDS_BROWSER_LOGIN', ''),
        (OpenedOnlyOnceError(), 'ONCE_ONLY', ''),
        (VideoDownloadError(), 'VIDEO', ''),
        (OSError(errno.ENOSPC, 'x'), 'DISK_FULL', ''),
        (full_database(), 'DISK_FULL', ''),
        (PermissionError(errno.EACCES, 'x'), 'NOT_WRITABLE', ''),
        (OSError(errno.EROFS, 'x'), 'NOT_WRITABLE', ''),
        (MoodleErrorAnswer('a page'), 'WEB_PAGE', ''),
        (MoodleErrorAnswer('x', 'invalidtoken'), 'LOGIN', 'invalidtoken'),
        (MoodleErrorAnswer('x', 'sitepolicynotagreed'), 'BROWSER', 'sitepolicynotagreed'),
        (MoodleErrorAnswer('x', 'sitemaintenance', 503), 'MAINTENANCE', 'sitemaintenance'),
        (MoodleErrorAnswer('x', 'nopermissions'), 'REFUSED', 'nopermissions'),
        (MoodleErrorAnswer('x', 'filenotfound', 404), 'MISSING', ''),
        (MoodleErrorAnswer('x', 'dbconnectionfailed'), 'SERVER', 'dbconnectionfailed'),
        (MoodleErrorAnswer('x', 'somethingnew'), 'OTHER', ''),
        (ValueError('No space left on device'), 'OTHER', ''),
        (None, 'OTHER', ''),
    ],
)
def test_kind_of_a_failed_download(error, kind, code):
    assert classify_failed_download(error) == DownloadFailure(DownloadFailureKind[kind], code)


@pytest.mark.parametrize(
    ('error', 'kind'),
    [
        (RequestRejectedError('x', 'invalidtoken'), 'LOGIN'),
        (RequestRejectedError('x', 'passwordisexpired'), 'BROWSER'),
        (RequestRejectedError('x', 'upgraderunning'), 'MAINTENANCE'),
        (RequestRejectedError('x', ['a', 'list']), 'UNEXPECTED'),
        (BadStatusError('x', 503), 'MAINTENANCE'),
        (BadStatusError('x', 502), 'CONNECTION'),
        (BadStatusError('x', 403), 'APP_ACCESS'),
        (NoWebServiceError('x'), 'APP_ACCESS'),
        (ConnectionError('x'), 'CONNECTION'),
        (TimeoutError(), 'CONNECTION'),
        (OSError(errno.ENOSPC, 'x'), 'DISK_FULL'),
        (full_database(), 'DISK_FULL'),
        (KeyError('x'), 'UNEXPECTED'),
    ],
)
def test_kind_of_a_failed_run(error, kind):
    assert classify_failed_run(error) == RunFailureKind[kind]


def test_a_bug_report_names_the_place_but_no_secret_and_no_folder():
    register_secret('secret-in-a-bug-report')
    with pytest.raises(TypeError) as crash:
        SslHelper.custom_requests_session(unknown_argument='secret-in-a-bug-report')
    in_the_test = describe_for_a_bug_report(crash.value)
    with pytest.raises(AttributeError) as crash:
        RequestHelper.recursive_urlencode(None)
    in_the_package = describe_for_a_bug_report(crash.value)
    long_text = describe_for_a_bug_report(RuntimeError('secret-in-a-bug-report\n' + 'x' * 5000))

    assert ', line ' not in in_the_test
    assert ' in moodle/request_helper.py, line ' in in_the_package
    assert str(Path(moodle_dl.__file__).parent) not in in_the_package
    assert 'secret-in-a-bug-report' not in in_the_test + long_text
    assert '\n' not in long_text
    assert len(long_text) < 400
