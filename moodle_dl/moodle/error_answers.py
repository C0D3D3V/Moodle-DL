"""
Tells the answers with which Moodle refuses a file from the file itself, because most of them have the status 200.
The rules follow `lib/filelib.php`, `lib/setuplib.php` and `core_renderer_ajax` of Moodle 4.5 and 5.3.
"""

import html
import json
import os
import re
from collections.abc import Mapping
from http import HTTPStatus

from aiohttp import ClientResponse

from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.moodle.pluginfile import is_file_script
from moodle_dl.types import File, MoodleURL

# Error messages of Moodle are much shorter, also with the stack trace of a developer.
MAX_ERROR_ANSWER_BYTES = 100_000
_MAX_REASON_LENGTH = 300
_HTML_TAG = re.compile(r'</?[a-zA-Z][^<>]*>')

_KEYS_OF_ERROR_ANSWER = frozenset({'error', 'errorcode', 'stacktrace', 'debuginfo', 'reproductionlink'})
# Old versions of Moodle send no code.
_REQUIRED_KEYS_WITHOUT_CODE = frozenset({'error', 'stacktrace', 'debuginfo'})

# Moodle sends this date with errors, never with a file.
_EXPIRES_OF_ERROR_ANSWER = 'Mon, 20 Aug 1969 09:23:00 GMT'

# Moodle checks these before it looks at what was asked for: webservice::authenticate_user() and lib/setup.php
CODES_FOR_EVERY_REQUEST = frozenset(
    {
        'accessexception',
        'cannotexecduringupgrade',
        'invalidtoken',
        'passwordisexpired',
        'sitemaintenance',
        'upgraderunning',
        'usernotconfirmed',
        'wsaccessusernologin',
        'wsaccessusersuspended',
    }
)

_CODES_OF_FILES_NOT_THERE = frozenset(
    {
        'activityisscheduledfordeletion',
        'filenotfound',
        'invalidarguments',
        'invalidcourseid',
        'invalidcoursemodule',
        'invalidrecord',
        'invalidrecordunknown',
        # These files exist, but the student can not open them.
        'noguest',
        'nopermissions',
        'requireloginerror',
        # A user without a picture
        'redirecterrordetected',
    }
)

_CODES_WITHOUT_VALID_TOKEN = frozenset({'invalidtoken', 'missingparam'})

_NEW_TOKEN_ADVICE = 'If this error stays, get a new token with `moodle-dl --new-token`.'
_BROWSER_ADVICE = 'Log in to Moodle in the browser once and do what it asks for.'
# Moodle does not know the token (any more), so the user has to log in again.
UNKNOWN_TOKEN = 'invalidtoken'
# Whatever the token may not do: one function, or everything if the service for apps is switched off. Also the first
# answer to an expired token, which Moodle deletes with it.
REFUSED_ACCESS = 'accessexception'
# The course is hidden, or the user would have to enrol in it first.
NO_ACCESS_TO_THE_COURSE = 'errorcoursecontextnotvalid'
# Moodle wants something from the user first.
CODES_FOR_THE_BROWSER = frozenset(
    {
        'forcepasswordchangenotice',
        'nopasswordchangeforced',
        'passwordisexpired',
        'sitepolicynotagreed',
        'usernotconfirmed',
        'usernotfullysetup',
    }
)
CODES_OF_MAINTENANCE = frozenset({'cannotexecduringupgrade', 'sitemaintenance', 'upgraderunning'})
# The student may not see exactly what was asked for. From Moodle 4.5: mod/quiz/classes/external.php,
# mod/workshop/classes/external.php and check_examples_assessed_before_assessment() in mod/workshop/locallib.php
# Not attempterror: a rule of the quiz refuses only at the moment, for example outside the network of the university.
CODES_OF_HIDDEN_CONTENT = frozenset(
    {
        'exampleneedassessed',
        'exampleneedsubmission',
        'nopermissions',
        'noreview',
        'noreviewattempt',
        'notingroup',
    }
)
_ADVICE = {
    UNKNOWN_TOKEN: _NEW_TOKEN_ADVICE,
    **dict.fromkeys(CODES_FOR_THE_BROWSER, _BROWSER_ADVICE),
}


class MoodleErrorAnswer(Exception):
    "Moodle answered the request for a file with an error."

    def __init__(self, reason: str, code: str = '', status: int = HTTPStatus.OK):
        "@param code: The errorcode of Moodle, empty if it sent a web page"
        super().__init__(reason, code)
        self.reason = reason
        self.code = code
        self.status = status
        # Set for a failure that stands for others with the same reason
        self.other_affected_files = 0

    @property
    def concerns_all_files(self) -> bool:
        "Only if the request had the token. Without one, Moodle complains about the request."
        return self.code in CODES_FOR_EVERY_REQUEST

    @property
    def is_overload(self) -> bool:
        "Unlike a missing database, it can concern single files."
        return self.code == '' and self.status == HTTPStatus.SERVICE_UNAVAILABLE

    @property
    def can_pass_in_seconds(self) -> bool:
        "Such an error is tried again after a longer time."
        return self.code == 'dbconnectionfailed' or self.is_overload

    @property
    def says_file_is_not_there(self) -> bool:
        return self.status == HTTPStatus.NOT_FOUND or self.code in _CODES_OF_FILES_NOT_THERE

    @property
    def is_lasting_without_token(self) -> bool:
        "Whether a request without the token gets the same answer in every run. A web page is most likely a login."
        if self.can_pass_in_seconds:
            return False
        return self.code == '' or self.code in _CODES_WITHOUT_VALID_TOKEN or self.says_file_is_not_there

    def __str__(self) -> str:
        text = f'Moodle sent an error instead of the file: {self.reason}'
        if self.code:
            text += f' ({self.code})'
        if self.other_affected_files > 0:
            text += (
                f'. Other files with the same problem: {self.other_affected_files}.'
                ' The log names them, and the next run tries again'
            )
        if self.code in _ADVICE:
            text += f'. {_ADVICE[self.code]}'
        return text


def parse_error_answer(content: bytes, status: int = HTTPStatus.OK) -> MoodleErrorAnswer | None:
    "@return: None if this is not exactly what Moodle writes for an error"
    if len(content) > MAX_ERROR_ANSWER_BYTES:
        return None
    try:
        answer = json.loads(content)
    except (ValueError, RecursionError):
        return None
    if (
        not isinstance(answer, dict)
        or not isinstance(answer.get('error'), str)
        or not _KEYS_OF_ERROR_ANSWER.issuperset(answer)
        or not ('errorcode' in answer or _REQUIRED_KEYS_WITHOUT_CODE.issubset(answer))
    ):
        return None
    # Moodle writes the message for a web page.
    reason = ' '.join(html.unescape(_HTML_TAG.sub(' ', answer['error'])).split())
    return MoodleErrorAnswer(reason[:_MAX_REASON_LENGTH], str(answer.get('errorcode') or ''), status)


def load_saved_error_answer(path: str) -> MoodleErrorAnswer | None:
    """
    Large files are not read.
    @return: None if the file is something else. Raises an OSError if it can not be read.
    """
    if os.path.getsize(path) > MAX_ERROR_ANSWER_BYTES:
        return None
    with open(path, 'rb') as saved_file:
        return parse_error_answer(saved_file.read())


def check_for_maintenance(url: str, moodle_url: MoodleURL, status: int, reason: str | None) -> None:
    """
    Raise MoodleErrorAnswer if the site is under maintenance. Answers of other sites are not checked.
    @param reason: The text after the HTTP status
    """
    if (
        status == HTTPStatus.SERVICE_UNAVAILABLE
        and 'maintenance' in (reason or '').lower()
        and find_path_on_moodle(url, moodle_url) is not None
    ):
        raise MoodleErrorAnswer('The site is under maintenance', 'sitemaintenance', status)


def is_saved_error_answer(path: str) -> bool:
    "Also False if the file can not be read"
    try:
        return load_saved_error_answer(path) is not None
    except (OSError, ValueError):
        return False


async def check_status_of_answer(response: ClientResponse, moodle_url: MoodleURL) -> None:
    "Raise MoodleErrorAnswer if the HTTP error comes from a file script of the site and tells a reason."
    check_for_maintenance(str(response.url), moodle_url, response.status, response.reason)
    if response.ok or not is_file_script(find_path_on_moodle(str(response.url), moodle_url)):
        return
    error = await _read_error_answer(response)
    if error is None and response.status == HTTPStatus.SERVICE_UNAVAILABLE:
        error = MoodleErrorAnswer('The server is overloaded or not available', status=response.status)
    if error is not None:
        raise error


async def _read_error_answer(response: ClientResponse) -> MoodleErrorAnswer | None:
    if _media_type(response.headers) != 'application/json':
        return None
    content = b''
    async for chunk in response.content.iter_chunked(MAX_ERROR_ANSWER_BYTES):
        content += chunk
        if len(content) > MAX_ERROR_ANSWER_BYTES:
            return None
    return parse_error_answer(content, response.status)


def check_address_of_answer(requested_url: str, final_url: str, moodle_url: MoodleURL) -> None:
    "Raise MoodleErrorAnswer if Moodle redirected the request for a file to one of its pages, like the login page."
    final_path = find_path_on_moodle(final_url, moodle_url)
    if (
        is_file_script(find_path_on_moodle(requested_url, moodle_url))
        and final_path is not None
        and not is_file_script(final_path)
    ):
        raise MoodleErrorAnswer(f'it leads to the page {final_path}')


def check_downloaded_answer(
    requested_url: str, final_url: str, moodle_url: MoodleURL, headers: Mapping[str, str], file: File, path: str
) -> None:
    """
    Raise MoodleErrorAnswer if the complete answer at path is not the file. Answers of other sites are not checked.
    @param file: What Moodle listed. Its size can be 0 if it is not known
    """
    check_address_of_answer(requested_url, final_url, moodle_url)
    if not is_file_script(find_path_on_moodle(requested_url, moodle_url)):
        return
    media_type = _media_type(headers)
    if media_type not in ('application/json', 'text/html'):
        return

    has_name = 'Content-Disposition' in headers
    listed_size = file.content_filesize if isinstance(file.content_filesize, int) else 0
    has_other_size = listed_size > 0 and os.path.getsize(path) != listed_size

    if media_type == 'application/json':
        # An error that occurs after the headers of the file were sent has its name too.
        is_sent_as_file = has_name and not has_date_of_error(headers)
        # A proxy can replace the date.
        if (not is_sent_as_file or has_other_size) and (error := load_saved_error_answer(path)) is not None:
            raise error
    elif not has_name and not file.content_isexternalfile and (listed_size <= 0 or has_other_size):
        # Moodle names every file it sends, but not its pages. The server of an external file can do as it likes.
        raise MoodleErrorAnswer('it is a web page, for example of a login or a firewall')


def has_date_of_error(headers: Mapping[str, str]) -> bool:
    return headers.get('Expires') == _EXPIRES_OF_ERROR_ANSWER


def _media_type(headers: Mapping[str, str]) -> str:
    return headers.get('Content-Type', '').partition(';')[0].strip().lower()
