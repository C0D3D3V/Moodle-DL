"""The kind of a failure comes from the type and the codes of an exception, never from its text."""

import errno
import sqlite3
import ssl
from pathlib import Path
from types import SimpleNamespace
from urllib.error import ContentTooShortError

import aiohttp
import pytest

import moodle_dl
from moodle_dl.censoring import register_secret
from moodle_dl.config import UnreadableChoiceError
from moodle_dl.core.errors import LoggedOutError
from moodle_dl.core.moved_folder import UnreadableDatabaseError
from moodle_dl.downloader.errors import (
    MissingCookiesError,
    OpenedOnlyOnceError,
    PartlyDownloadedActivityError,
    VideoDownloadError,
)
from moodle_dl.failures import (
    NEXT_TRIES,
    DownloadFailureKind,
    ExpiredLoginError,
    LoginFailureKind,
    RunFailureKind,
    can_a_scan_help,
    classify_failed_download,
    classify_failed_login,
    classify_failed_run,
    describe_for_a_bug_report,
    find_folder_of_problem,
)
from moodle_dl.moodle.error_answers import MoodleErrorAnswer
from moodle_dl.moodle.request_helper import (
    BadStatusError,
    NoWebServiceError,
    RequestHelper,
    RequestRejectedError,
    RetryableRequestError,
)
from moodle_dl.utils import SslHelper


def http_error(status: int) -> aiohttp.ClientResponseError:
    return aiohttp.ClientResponseError(SimpleNamespace(real_url='http://moodle.invalid'), (), status=status)


def database_error(code: int) -> sqlite3.Error:
    error = sqlite3.OperationalError('any text')
    error.sqlite_errorcode = code
    return error


def certificate_error(wrapper: type) -> Exception:
    "As it arrives from a library, which wraps it"
    try:
        try:
            raise ssl.SSLCertVerificationError('expired')
        except ssl.SSLCertVerificationError:
            raise wrapper('no connection') from None
    except wrapper as error:
        return error


def file_in_use() -> OSError:
    error = PermissionError(errno.EACCES, 'x')
    error.winerror = 32
    return error


def not_connected() -> aiohttp.ClientConnectorError:
    key = SimpleNamespace(ssl=True, host='moodle.invalid', port=443)
    return aiohttp.ClientConnectorError(key, ConnectionRefusedError(errno.ECONNREFUSED, 'refused'))


@pytest.mark.parametrize(
    ('error', 'kind', 'code'),
    [
        (TimeoutError(), 'TIMEOUT', ''),
        (aiohttp.ServerTimeoutError(), 'TIMEOUT', ''),
        (http_error(504), 'TIMEOUT', '504'),
        (aiohttp.ServerDisconnectedError(), 'INTERRUPTED', ''),
        (aiohttp.ClientPayloadError(), 'INTERRUPTED', ''),
        (ConnectionResetError(), 'INTERRUPTED', ''),
        (ContentTooShortError('short', b''), 'INTERRUPTED', ''),
        (http_error(403), 'REFUSED', '403'),
        (not_connected(), 'NOT_CONNECTED', ''),
        (certificate_error(ConnectionError), 'CERTIFICATE', ''),
        (http_error(404), 'MISSING', '404'),
        (http_error(410), 'MISSING', '410'),
        (http_error(500), 'SERVER', '500'),
        (http_error(429), 'TOO_MANY_REQUESTS', '429'),
        (http_error(418), 'BAD_STATUS', '418'),
        (MissingCookiesError(), 'NEEDS_BROWSER_LOGIN', ''),
        (OpenedOnlyOnceError(), 'ONCE_ONLY', ''),
        (PartlyDownloadedActivityError(), 'PARTLY', ''),
        (VideoDownloadError(), 'VIDEO', ''),
        (OSError(errno.ENOSPC, 'x'), 'DISK_FULL', ''),
        (database_error(sqlite3.SQLITE_FULL), 'DISK_FULL', ''),
        (PermissionError(errno.EACCES, 'x'), 'NOT_WRITABLE', ''),
        (OSError(errno.EROFS, 'x'), 'NOT_WRITABLE', ''),
        (file_in_use(), 'FILE_IN_USE', ''),
        (MoodleErrorAnswer('a page'), 'WEB_PAGE', ''),
        (MoodleErrorAnswer('x', 'invalidtoken'), 'LOGIN', 'invalidtoken'),
        (MoodleErrorAnswer('x', 'accessexception'), 'REFUSED', 'accessexception'),
        (MoodleErrorAnswer('x', 'sitepolicynotagreed'), 'BROWSER', 'sitepolicynotagreed'),
        (MoodleErrorAnswer('x', 'sitemaintenance', 503), 'MAINTENANCE', 'sitemaintenance'),
        (MoodleErrorAnswer('x', 'nopermissions'), 'REFUSED', 'nopermissions'),
        (MoodleErrorAnswer('x', 'filenotfound', 404), 'MISSING', '404'),
        (MoodleErrorAnswer('x', 'filenotfound'), 'MISSING', '404'),
        (MoodleErrorAnswer('x', 'dbconnectionfailed'), 'SERVER', 'dbconnectionfailed'),
        (MoodleErrorAnswer('x', 'somethingnew'), 'OTHER', 'somethingnew'),
        (ValueError('No space left on device'), 'OTHER', ''),
        (None, 'OTHER', ''),
    ],
)
def test_kind_of_a_failed_download(error, kind, code):
    failure = classify_failed_download(error)

    assert (failure.kind, failure.code) == (DownloadFailureKind[kind], code)


@pytest.mark.parametrize(
    ('error', 'text'),
    [
        (ValueError('a strange\nreason'), 'a strange reason'),
        (RuntimeError(''), 'RuntimeError'),
        (MoodleErrorAnswer('Coding error', 'codingerror'), 'Coding error (codingerror)'),
        (TimeoutError('slow'), ''),
        (http_error(418), ''),
        (None, ''),
    ],
)
def test_the_text_of_an_error_is_only_kept_if_its_kind_says_nothing(error, text):
    if isinstance(error, MoodleErrorAnswer):
        error.other_affected_files = 40

    assert classify_failed_download(error).technical_text == text


@pytest.mark.parametrize(
    ('error', 'kind'),
    [
        (ExpiredLoginError(), 'LOGIN'),
        (LoggedOutError(), 'LOGGED_OUT'),
        (RequestRejectedError('x', 'invalidtoken'), 'LOGIN'),
        (RequestRejectedError('x', 'accessexception'), 'APP_ACCESS'),
        (RequestRejectedError('x', 'passwordisexpired'), 'BROWSER'),
        (RequestRejectedError('x', 'upgraderunning'), 'MAINTENANCE'),
        (RequestRejectedError('x', ['a', 'list']), 'UNEXPECTED'),
        (BadStatusError(503, 'x'), 'MAINTENANCE'),
        (BadStatusError(502, 'x'), 'MOODLE_PROBLEM'),
        (BadStatusError(429, 'x'), 'MOODLE_PROBLEM'),
        (BadStatusError(403, 'x'), 'APP_ACCESS'),
        (NoWebServiceError(), 'APP_ACCESS'),
        (ConnectionError('x'), 'CONNECTION'),
        (certificate_error(ConnectionError), 'CERTIFICATE'),
        (RetryableRequestError('x', 'ex_unabletolock'), 'MOODLE_PROBLEM'),
        (TimeoutError(), 'CONNECTION'),
        (OSError(errno.ENOSPC, 'x'), 'DISK_FULL'),
        (database_error(sqlite3.SQLITE_FULL), 'DISK_FULL'),
        (PermissionError(errno.EACCES, 'x'), 'NOT_WRITABLE'),
        (database_error(sqlite3.SQLITE_READONLY), 'NOT_WRITABLE'),
        (database_error(sqlite3.SQLITE_CORRUPT), 'DATABASE'),
        (sqlite3.OperationalError('no such table: files'), 'DATABASE'),
        (UnreadableDatabaseError(Path('x'), database_error(sqlite3.SQLITE_CANTOPEN)), 'DATABASE'),
        (UnreadableChoiceError('x'), 'CHOICE_OF_COURSES'),
        (KeyError('x'), 'UNEXPECTED'),
    ],
)
def test_kind_of_a_failed_run(error, kind):
    assert classify_failed_run(error) == RunFailureKind[kind]


@pytest.mark.parametrize(('code', 'kind'), [(sqlite3.SQLITE_NOTADB, 'DATABASE'), (sqlite3.SQLITE_FULL, 'DISK_FULL')])
def test_a_database_that_can_not_be_opened_has_the_kind_of_its_own_error(code, kind):
    error = RuntimeError('Could not open the database')
    error.__cause__ = database_error(code)

    assert classify_failed_run(error) == RunFailureKind[kind]
    assert find_folder_of_problem(error, 'downloads', 'database') == 'database'


@pytest.mark.parametrize(
    ('error', 'kind'),
    [
        (RequestRejectedError('any text', 'invalidlogin'), LoginFailureKind.WRONG_PASSWORD),
        (RequestRejectedError('any text', 'usernotconfirmed'), LoginFailureKind.NOT_CONFIRMED),
        (RequestRejectedError('any text', 'passwordisexpired'), LoginFailureKind.PASSWORD_TO_CHANGE),
        (RequestRejectedError('any text', 'cannotcreatetoken'), LoginFailureKind.ACCOUNT_REFUSED),
        (RequestRejectedError('any text', 'enablewsdescription'), LoginFailureKind.APP_ACCESS),
        (RequestRejectedError('any text', 'sitemaintenance'), LoginFailureKind.MOODLE_PROBLEM),
        (RequestRejectedError('any text', ['x']), LoginFailureKind.OTHER),
        (BadStatusError(403, 'http://moodle.invalid'), LoginFailureKind.APP_ACCESS),
        (NoWebServiceError(), LoginFailureKind.APP_ACCESS),
        (BadStatusError(429, 'http://moodle.invalid'), LoginFailureKind.MOODLE_PROBLEM),
        (BadStatusError(500, 'http://moodle.invalid'), LoginFailureKind.MOODLE_PROBLEM),
        (BadStatusError(503, 'http://moodle.invalid'), LoginFailureKind.MOODLE_PROBLEM),
        (ConnectionError('any text'), LoginFailureKind.CONNECTION),
        (RuntimeError('any text'), LoginFailureKind.OTHER),
        (PermissionError(errno.EACCES, 'any text'), LoginFailureKind.NOT_SAVED),
    ],
)
def test_kind_of_a_failed_login(error, kind):
    assert classify_failed_login(error) is kind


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


def test_every_kind_of_failure_says_what_a_next_try_can_do():
    assert set(NEXT_TRIES) == set(DownloadFailureKind)


def test_a_scan_does_not_help_against_what_the_user_or_the_teacher_has_to_change():
    helped = {kind.name for kind in DownloadFailureKind if can_a_scan_help(kind)}

    assert helped == {
        *('TIMEOUT', 'NOT_CONNECTED', 'CERTIFICATE', 'INTERRUPTED', 'MISSING', 'TOO_MANY_REQUESTS', 'SERVER'),
        *('MAINTENANCE', 'VIDEO', 'OTHER'),
    }
