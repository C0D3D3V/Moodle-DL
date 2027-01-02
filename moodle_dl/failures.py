"""
Which kind of failure an exception is, without reading its text. The front ends and the notifications have a sentence
for each kind.
"""

import errno
import os
import sqlite3
import ssl
import traceback
from dataclasses import dataclass
from enum import Enum, auto
from http import HTTPStatus
from pathlib import Path
from urllib.error import ContentTooShortError

import aiohttp
from requests.exceptions import RequestException

from moodle_dl.config import UnreadableChoiceError
from moodle_dl.config_reading import UnreadableSettingError
from moodle_dl.downloader.errors import (
    MissingCookiesError,
    OpenedOnlyOnceError,
    PartlyDownloadedActivityError,
    VideoDownloadError,
)
from moodle_dl.error_text import describe_error, describe_error_with_type
from moodle_dl.language import N_
from moodle_dl.moodle.error_answers import (
    CODES_FOR_THE_BROWSER,
    CODES_OF_MAINTENANCE,
    REFUSED_ACCESS,
    UNKNOWN_TOKEN,
    MoodleErrorAnswer,
)
from moodle_dl.moodle.login_guard import (
    FileElsewhereError,
    LoggedOutError,
    LoginNeededError,
    MovedMoodleError,
    UnencryptedFileError,
    UnencryptedMoodleError,
)
from moodle_dl.moodle.request_helper import (
    BadStatusError,
    BusyMoodleError,
    NoWebServiceError,
    RequestHelper,
    RequestRejectedError,
    RetryableRequestError,
)
from moodle_dl.sqlite_transaction import error_code
from moodle_dl.version import __version__

_PACKAGE_FOLDER = Path(__file__).parent
_LONGEST_ERROR_TEXT = 300
_FULL_DISK = (errno.ENOSPC, getattr(errno, 'EDQUOT', errno.ENOSPC))
_NOT_WRITABLE = (errno.EACCES, errno.EPERM, errno.EROFS)
# ERROR_SHARING_VIOLATION and ERROR_LOCK_VIOLATION
_FILE_IN_USE_ON_WINDOWS = (32, 33)
_CODES_OF_REFUSED_FILES = frozenset({REFUSED_ACCESS, 'noguest', 'nopermissions', 'requireloginerror'})
_CONNECTION_ERRORS = (ConnectionError, TimeoutError, RequestException, aiohttp.ClientError)


class DownloadFailureKind(Enum):
    TIMEOUT = auto()
    NOT_CONNECTED = auto()
    CERTIFICATE = auto()
    INTERRUPTED = auto()
    REFUSED = auto()
    MISSING = auto()
    TOO_MANY_REQUESTS = auto()
    SERVER = auto()
    # Every other HTTP status
    BAD_STATUS = auto()
    WEB_PAGE = auto()
    VIDEO = auto()
    NEEDS_BROWSER_LOGIN = auto()
    ONCE_ONLY = auto()
    # An activity that is opened only once, and some of its videos arrived
    PARTLY = auto()
    DISK_FULL = auto()
    NOT_WRITABLE = auto()
    FILE_IN_USE = auto()
    LOGIN = auto()
    BROWSER = auto()
    MAINTENANCE = auto()
    # The request would have taken the token or the cookies to another server, or over a connection that anybody can
    # read.
    ELSEWHERE = auto()
    UNENCRYPTED = auto()
    OTHER = auto()


class NextTry(Enum):
    "What the next run, or a new scan in the window, can do about a failed file."

    # The user does not have to do anything.
    CAN_WORK_BY_ITSELF = auto()
    CAN_WORK = auto()
    # Moodle-DL tries it again, but that is useless before the user or the teacher has changed something.
    NEEDS_A_CHANGE = auto()
    # There is no next try before the user has done something, or it is useless.
    NEEDS_THE_USER = auto()


NEXT_TRIES = {
    DownloadFailureKind.TIMEOUT: NextTry.CAN_WORK_BY_ITSELF,
    DownloadFailureKind.NOT_CONNECTED: NextTry.CAN_WORK_BY_ITSELF,
    DownloadFailureKind.CERTIFICATE: NextTry.CAN_WORK_BY_ITSELF,
    DownloadFailureKind.INTERRUPTED: NextTry.CAN_WORK_BY_ITSELF,
    DownloadFailureKind.MISSING: NextTry.CAN_WORK_BY_ITSELF,
    DownloadFailureKind.TOO_MANY_REQUESTS: NextTry.CAN_WORK_BY_ITSELF,
    DownloadFailureKind.SERVER: NextTry.CAN_WORK_BY_ITSELF,
    DownloadFailureKind.MAINTENANCE: NextTry.CAN_WORK_BY_ITSELF,
    DownloadFailureKind.VIDEO: NextTry.CAN_WORK,
    DownloadFailureKind.OTHER: NextTry.CAN_WORK,
    DownloadFailureKind.REFUSED: NextTry.NEEDS_A_CHANGE,
    DownloadFailureKind.BAD_STATUS: NextTry.NEEDS_A_CHANGE,
    DownloadFailureKind.WEB_PAGE: NextTry.NEEDS_A_CHANGE,
    DownloadFailureKind.DISK_FULL: NextTry.NEEDS_A_CHANGE,
    DownloadFailureKind.NOT_WRITABLE: NextTry.NEEDS_A_CHANGE,
    DownloadFailureKind.FILE_IN_USE: NextTry.NEEDS_A_CHANGE,
    DownloadFailureKind.ELSEWHERE: NextTry.NEEDS_A_CHANGE,
    DownloadFailureKind.UNENCRYPTED: NextTry.NEEDS_A_CHANGE,
    DownloadFailureKind.NEEDS_BROWSER_LOGIN: NextTry.NEEDS_THE_USER,
    DownloadFailureKind.ONCE_ONLY: NextTry.NEEDS_THE_USER,
    DownloadFailureKind.PARTLY: NextTry.NEEDS_THE_USER,
    DownloadFailureKind.LOGIN: NextTry.NEEDS_THE_USER,
    DownloadFailureKind.BROWSER: NextTry.NEEDS_THE_USER,
}


def can_a_scan_help(kind: DownloadFailureKind) -> bool:
    "Without anything else that the user has to do before"
    return NEXT_TRIES[kind] in (NextTry.CAN_WORK_BY_ITSELF, NextTry.CAN_WORK)


class LoginFailureKind(Enum):
    # The user name or the password is wrong.
    WRONG_PASSWORD = auto()
    # The user has not opened the link in the first mail of the Moodle yet.
    NOT_CONFIRMED = auto()
    # The Moodle wants a new password first, which only its web pages can take.
    PASSWORD_TO_CHANGE = auto()
    # The Moodle lets apps in, but not this account.
    ACCOUNT_REFUSED = auto()
    CONNECTION = auto()
    # A server answered, but not as a Moodle that lets apps in.
    APP_ACCESS = auto()
    # It passes by itself.
    MOODLE_PROBLEM = auto()
    REFUSED_TOKEN = auto()
    # It would have gone on without encryption.
    UNENCRYPTED = auto()
    # It would have gone on at another server.
    MOVED = auto()
    # The Moodle let the user in, but the files of the program can not be changed.
    NOT_SAVED = auto()
    OTHER = auto()


# Those of login/token.php and of the check for a new token in Moodle 4.5 and 5.3
_KINDS_OF_REFUSED_LOGINS = {
    'invalidlogin': LoginFailureKind.WRONG_PASSWORD,
    'usernotconfirmed': LoginFailureKind.NOT_CONFIRMED,
    'forcepasswordchangenotice': LoginFailureKind.PASSWORD_TO_CHANGE,
    'passwordisexpired': LoginFailureKind.PASSWORD_TO_CHANGE,
    'restoredaccountresetpassword': LoginFailureKind.PASSWORD_TO_CHANGE,
    'cannotcreatetoken': LoginFailureKind.ACCOUNT_REFUSED,
    'invalidiptoken': LoginFailureKind.ACCOUNT_REFUSED,
    'missingrequiredcapability': LoginFailureKind.ACCOUNT_REFUSED,
    'nocapabilitytousethisservice': LoginFailureKind.ACCOUNT_REFUSED,
    'noguest': LoginFailureKind.ACCOUNT_REFUSED,
    'usernotallowed': LoginFailureKind.ACCOUNT_REFUSED,
    'enablewsdescription': LoginFailureKind.APP_ACCESS,
    'servicenotavailable': LoginFailureKind.APP_ACCESS,
}


class RunFailureKind(Enum):
    LOGIN = auto()
    # config.json has no token.
    LOGGED_OUT = auto()
    # The Moodle leads to another server, or away from encryption. Both need a new login.
    MOVED = auto()
    # The server says that it is not for good.
    MOVED_FOR_NOW = auto()
    UNENCRYPTED = auto()
    BROWSER = auto()
    CONNECTION = auto()
    # It answered, but could not do its work.
    MOODLE_PROBLEM = auto()
    CERTIFICATE = auto()
    MAINTENANCE = auto()
    APP_ACCESS = auto()
    DISK_FULL = auto()
    NOT_WRITABLE = auto()
    # It is damaged, or another program holds it.
    DATABASE = auto()
    # config.json does not say which courses the user wants.
    CHOICE_OF_COURSES = auto()
    # See UnreadableSettingError
    SETTING = auto()
    # The files are there, and only the command of the user after the download has failed.
    COMMAND = auto()
    UNEXPECTED = auto()


@dataclass(frozen=True)
class DownloadFailure:
    kind: DownloadFailureKind
    # The HTTP status or the error code of Moodle, empty if there is none
    code: str = ''
    # In English, only if the kind does not explain the failure
    technical_text: str = ''
    # The file fails only because the user has not allowed this server to get the token without encryption.
    server_to_allow: str = ''


def classify_failed_download(error: BaseException | None) -> DownloadFailure:
    kind, code = _kind_of_failed_download(error)
    explains_nothing = kind in (DownloadFailureKind.OTHER, DownloadFailureKind.NOT_CONNECTED)
    return DownloadFailure(
        kind,
        code,
        _describe(error) if explains_nothing and error is not None else '',
        error.server_to_allow if isinstance(error, UnencryptedFileError) else '',
    )


def _kind_of_failed_download(error: BaseException | None) -> tuple[DownloadFailureKind, str]:
    kinds = DownloadFailureKind
    if isinstance(error, MoodleErrorAnswer):
        return _kind_of_error_answer(error)
    if isinstance(error, aiohttp.ClientResponseError):
        return _kind_of_status(error.status)
    if _is_refused_certificate(error):
        return kinds.CERTIFICATE, ''
    for error_class, kind in (
        (MissingCookiesError, kinds.NEEDS_BROWSER_LOGIN),
        (PartlyDownloadedActivityError, kinds.PARTLY),
        (OpenedOnlyOnceError, kinds.ONCE_ONLY),
        (VideoDownloadError, kinds.VIDEO),
        (FileElsewhereError, kinds.ELSEWHERE),
        (UnencryptedFileError, kinds.UNENCRYPTED),
        (TimeoutError, kinds.TIMEOUT),
        ((aiohttp.ClientConnectorError, ConnectionRefusedError), kinds.NOT_CONNECTED),
        ((aiohttp.ClientConnectionError, aiohttp.ClientPayloadError), kinds.INTERRUPTED),
        ((ConnectionError, ContentTooShortError), kinds.INTERRUPTED),
    ):
        if isinstance(error, error_class):
            return kind, ''
    if _is_full_disk(error):
        return kinds.DISK_FULL, ''
    if getattr(error, 'winerror', None) in _FILE_IN_USE_ON_WINDOWS:
        return kinds.FILE_IN_USE, ''
    return (kinds.NOT_WRITABLE if _is_not_writable(error) else kinds.OTHER), ''


def _kind_of_error_answer(error: MoodleErrorAnswer) -> tuple[DownloadFailureKind, str]:
    kinds = DownloadFailureKind
    for codes, kind in (
        ((UNKNOWN_TOKEN,), kinds.LOGIN),
        (CODES_FOR_THE_BROWSER, kinds.BROWSER),
        (CODES_OF_MAINTENANCE, kinds.MAINTENANCE),
        (_CODES_OF_REFUSED_FILES, kinds.REFUSED),
    ):
        if error.code in codes:
            return kind, error.code
    if error.code == 'filenotfound':
        return kinds.MISSING, str(int(HTTPStatus.NOT_FOUND))
    if error.can_pass_in_seconds:
        return kinds.SERVER, error.code or str(int(error.status))
    if error.status != HTTPStatus.OK:
        return _kind_of_status(error.status)
    return (kinds.OTHER if error.code else kinds.WEB_PAGE), error.code


def _kind_of_status(status: int) -> tuple[DownloadFailureKind, str]:
    kinds = DownloadFailureKind
    kind_of_status = {
        HTTPStatus.REQUEST_TIMEOUT: kinds.TIMEOUT,
        HTTPStatus.GATEWAY_TIMEOUT: kinds.TIMEOUT,
        HTTPStatus.UNAUTHORIZED: kinds.REFUSED,
        HTTPStatus.FORBIDDEN: kinds.REFUSED,
        HTTPStatus.NOT_FOUND: kinds.MISSING,
        HTTPStatus.GONE: kinds.MISSING,
        HTTPStatus.TOO_MANY_REQUESTS: kinds.TOO_MANY_REQUESTS,
    }
    other_kind = kinds.SERVER if status >= HTTPStatus.INTERNAL_SERVER_ERROR else kinds.BAD_STATUS
    return kind_of_status.get(status, other_kind), str(int(status))


class CommandFailureKind(Enum):
    WRONG_ENTRY = auto()
    NOT_FOUND = auto()
    NOT_STARTED = auto()
    EXIT_STATUS = auto()
    TIME_LIMIT = auto()
    # Something else on the computer has ended it.
    KILLED = auto()


REASONS_OF_A_FAILED_COMMAND = {
    CommandFailureKind.NOT_FOUND: N_('The program was not found on this computer.'),
    CommandFailureKind.NOT_STARTED: N_('This computer could not start it.'),
    CommandFailureKind.EXIT_STATUS: N_('It ended with error {status}.'),
    CommandFailureKind.TIME_LIMIT: N_('It was ended after one hour, because other runs have to wait for it.'),
    CommandFailureKind.KILLED: N_('Something else on this computer ended it.'),
}


class PostSyncCommandError(Exception):
    "The files are saved all the same. The text has neither an argument nor output of the command."

    def __init__(self, kind: CommandFailureKind, name: str = '', exit_status: int = 0, last_line: str = '') -> None:
        """
        @param name: Empty if the entry in config.json is wrong
        @param last_line: Of the output, without the secrets that are known. It is foreign text, so only the window
            shows it.
        """
        self.kind = kind
        self.name = name
        self.exit_status = exit_status
        self.last_line = last_line
        if kind is CommandFailureKind.WRONG_ENTRY:
            text = (
                'Your files are saved, but no command ran after the download: the entry post_sync_command in'
                ' config.json must be a text in which each quote has its end.'
            )
        else:
            text = (
                f'Your files are saved, but the command {name} from config.json (post_sync_command) did not work.'
                f' {REASONS_OF_A_FAILED_COMMAND[kind].format(status=exit_status)}'
            )
        super().__init__(text)


class ArchiveNotMovedError(Exception):
    "Its cause is the failure. See follow_moved_moodle()"

    def __str__(self) -> str:
        return (
            'Your files do not have the new address yet. Nothing was changed, and you stay logged in.'
            f' {describe_error(self.__cause__)}'
        )


def _error_of_database(error: BaseException) -> BaseException:
    """
    StateRecorder raises a RuntimeError if it can not open the database. Its cause is an OSError if it can not save a
    copy before an update.
    """
    if isinstance(error, ArchiveNotMovedError):
        error = error.__cause__
    is_no_copy = isinstance(error, RuntimeError) and isinstance(error.__cause__, OSError)
    return error.__cause__ if is_no_copy or isinstance(error.__cause__, sqlite3.Error) else error


def classify_failed_run(error: BaseException) -> RunFailureKind:
    kinds = RunFailureKind
    error = _error_of_database(error)
    if isinstance(error, ExpiredLoginError):
        return kinds.LOGIN
    if isinstance(error, LoggedOutError):
        return kinds.LOGGED_OUT
    if isinstance(error, MovedMoodleError):
        return kinds.MOVED_FOR_NOW if error.is_temporary else kinds.MOVED
    if isinstance(error, UnencryptedMoodleError):
        return kinds.UNENCRYPTED
    if isinstance(error, PostSyncCommandError):
        return kinds.COMMAND
    if isinstance(error, UnreadableChoiceError):
        return kinds.CHOICE_OF_COURSES
    if isinstance(error, UnreadableSettingError):
        return kinds.SETTING
    if isinstance(error, NoWebServiceError):
        return kinds.APP_ACCESS
    if isinstance(error, BadStatusError):
        return _kind_of_run_with_status(error.status)
    # It comes from the answer of a server, so it can have any type.
    code = str(error.error_code) if isinstance(error, RequestRejectedError) else ''
    for codes, kind in (
        ((UNKNOWN_TOKEN,), kinds.LOGIN),
        ((REFUSED_ACCESS,), kinds.APP_ACCESS),
        (CODES_FOR_THE_BROWSER, kinds.BROWSER),
        (CODES_OF_MAINTENANCE, kinds.MAINTENANCE),
    ):
        if code in codes:
            return kind
    if _is_refused_certificate(error):
        return kinds.CERTIFICATE
    if isinstance(error, (BusyMoodleError, RetryableRequestError)):
        return kinds.MOODLE_PROBLEM
    if isinstance(error, _CONNECTION_ERRORS):
        return kinds.CONNECTION
    if _is_full_disk(error):
        return kinds.DISK_FULL
    if _is_not_writable(error):
        return kinds.NOT_WRITABLE
    return kinds.DATABASE if isinstance(error, sqlite3.Error) else kinds.UNEXPECTED


def describe_failed_run(error: BaseException) -> str:
    "In English and without secrets, for the page. The text of an unexpected error says nothing without its type."
    explains_itself = isinstance(
        error,
        (
            OSError,
            ValueError,
            RuntimeError,
            sqlite3.Error,
            RequestRejectedError,
            ArchiveNotMovedError,
        ),
    )
    return describe_error(error) if explains_itself else describe_error_with_type(error)


def is_fault_of_one_function(error: BaseException) -> bool:
    """
    Whether the Moodle answers, but can not do this one thing. False if every other function would fail too, or if the
    user has to do something first.
    """
    kinds = RunFailureKind
    return isinstance(error, (RequestRejectedError, NoWebServiceError, BadStatusError)) and classify_failed_run(
        error
    ) not in (kinds.LOGIN, kinds.BROWSER, kinds.MAINTENANCE)


class RefusedTokenError(ValueError):
    def __init__(self) -> None:
        super().__init__('Moodle does not accept this token. It may have expired. Log in another way to get a new one.')


class ExpiredLoginError(LoginNeededError):
    "The Moodle does not accept the saved login any more."

    def __init__(self) -> None:
        super().__init__('Your login has expired. Log in again with `moodle-dl --new-token`.')


def classify_failed_login(error: BaseException) -> LoginFailureKind:
    kinds = LoginFailureKind
    if isinstance(error, RefusedTokenError):
        return kinds.REFUSED_TOKEN
    if isinstance(error, UnencryptedMoodleError):
        return kinds.UNENCRYPTED
    if isinstance(error, MovedMoodleError):
        return kinds.MOVED
    passes = classify_failed_run(error) in (RunFailureKind.MOODLE_PROBLEM, RunFailureKind.MAINTENANCE)
    if isinstance(error, RequestRejectedError):
        # It comes from the answer of a server, so it can have any type.
        return kinds.MOODLE_PROBLEM if passes else _KINDS_OF_REFUSED_LOGINS.get(str(error.error_code), kinds.OTHER)
    if isinstance(error, (BadStatusError, NoWebServiceError)):
        return kinds.MOODLE_PROBLEM if passes else kinds.APP_ACCESS
    if isinstance(error, ConnectionError):
        return kinds.CONNECTION
    return kinds.NOT_SAVED if isinstance(error, OSError) else kinds.OTHER


def _kind_of_run_with_status(status: int) -> RunFailureKind:
    if status == HTTPStatus.SERVICE_UNAVAILABLE:
        return RunFailureKind.MAINTENANCE
    passes_by_itself = status >= HTTPStatus.INTERNAL_SERVER_ERROR or status in RequestHelper.RETRYABLE_STATUSES
    return RunFailureKind.MOODLE_PROBLEM if passes_by_itself else RunFailureKind.APP_ACCESS


def _is_refused_certificate(error: BaseException | None) -> bool:
    "Every library wraps the error of ssl in one of its own."
    if not isinstance(error, _CONNECTION_ERRORS):
        return False
    seen: set[int] = set()
    while error is not None and id(error) not in seen:
        if isinstance(error, ssl.SSLCertVerificationError):
            return True
        seen.add(id(error))
        error = error.__context__
    return False


def _is_full_disk(error: BaseException | None) -> bool:
    if isinstance(error, sqlite3.Error):
        return error_code(error) == sqlite3.SQLITE_FULL
    return isinstance(error, OSError) and error.errno in _FULL_DISK


def find_folder_of_problem(error: BaseException, download_folder: str, database_folder: str) -> str:
    "@return: The folder that is full or must not be written to"
    error = _error_of_database(error)
    if isinstance(error, sqlite3.Error):
        return database_folder
    path = getattr(error, 'filename', None)
    if not isinstance(path, str):
        return download_folder
    return path if os.path.isdir(path) else os.path.dirname(os.path.abspath(path))


def _is_not_writable(error: BaseException | None) -> bool:
    if isinstance(error, sqlite3.Error):
        return error_code(error) in (sqlite3.SQLITE_READONLY, sqlite3.SQLITE_CANTOPEN)
    return isinstance(error, OSError) and error.errno in _NOT_WRITABLE


def _describe(error: BaseException) -> str:
    "One line in English, without secrets"
    if isinstance(error, MoodleErrorAnswer):
        # Its own text also has advice, and the number of the other files.
        error = RuntimeError(f'{error.reason} ({error.code})')
    text = ' '.join(describe_error(error).split())
    if len(text) > _LONGEST_ERROR_TEXT:
        text = text[:_LONGEST_ERROR_TEXT] + '...'
    return text


def describe_for_a_bug_report(error: BaseException) -> str:
    "One line in English with the place in the code. Without secrets, and without the folder of the installation."
    place = ''
    for frame in traceback.extract_tb(error.__traceback__):
        path = Path(frame.filename)
        if path.is_relative_to(_PACKAGE_FOLDER):
            place = f' in {path.relative_to(_PACKAGE_FOLDER).as_posix()}, line {frame.lineno}'
    text = _describe(error).removeprefix(type(error).__name__)
    return f'Moodle-DL {__version__}: {type(error).__name__} {text}'.rstrip() + place
