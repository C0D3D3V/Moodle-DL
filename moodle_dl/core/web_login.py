"""
The login on a web page of the Moodle or of the university: start_web_login() names the address to open,
log_in_with_web_answer() takes the answer that Moodle shows at the end. Ported from the Moodle app 5.3.0:
src/core/features/login/services/login-helper.ts, prepareForSSOLogin() and validateBrowserSSOLogin().
"""

import base64
import hashlib
import hmac
import re
import secrets
from enum import Enum, IntEnum, auto
from http import HTTPStatus
from typing import Any
from urllib.parse import unquote, urlencode, urljoin

from moodle_dl.censoring import register_secret
from moodle_dl.core.login import save_login
from moodle_dl.core.session import Session
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import NoWebServiceError, RequestHelper, RequestRejectedError
from moodle_dl.types import MoodleURL

LOGIN_PAGE = 'login/index.php'
_LAUNCH_PAGE = 'admin/tool/mobile/launch.php'
# Sites can rename the folder `admin`.
_LAUNCH_PAGE_OF_A_SITE = re.compile(r'[\w.-]+(/[\w.-]+)*/tool/mobile/launch\.php')
# Where Moodle leads to after a login that has lost its target.
_HOME_PAGES = frozenset({'', 'index.php', 'my/', 'my/index.php', 'my/courses.php'})
_PASSPORT_BYTES = 16
_ANSWER = re.compile(r'[a-z][a-z0-9+.-]*://token=(?P<coded>[a-z0-9+/]+={0,2})/?(#.*)?', re.IGNORECASE)
_TOKEN = re.compile(r'[A-Za-z0-9]{32}')
_PRIVATE_TOKEN = re.compile(r'[A-Za-z0-9]{64}')


class WebAnswerProblem(Enum):
    # For example the address of the page, and not the one of its link
    NO_ANSWER = auto()
    INCOMPLETE = auto()
    # Of an older try, of another Moodle, or made by somebody else
    OTHER_LOGIN = auto()


class WebAnswerError(ValueError):
    _TEXTS = {
        WebAnswerProblem.NO_ANSWER: 'This is not the answer of a login.',
        WebAnswerProblem.INCOMPLETE: 'The answer of the login is not complete.',
        WebAnswerProblem.OTHER_LOGIN: 'The answer belongs to another login.',
    }

    def __init__(self, problem: WebAnswerProblem):
        super().__init__(self._TEXTS[problem])
        self.problem = problem


class UnencryptedMoodleError(ValueError):
    def __init__(self) -> None:
        super().__init__(
            'This Moodle works only without encryption, so others in the network can read your login. If you accept'
            ' that, enter its address with http:// in front.'
        )


class TypeOfLogin(IntEnum):
    "The setting typeoflogin of the Moodle, which says how the Moodle app logs in"

    # A form of the app
    APP = 1
    BROWSER = 2
    EMBEDDED_BROWSER = 3


class NextStep(Enum):
    WAIT = auto()
    OPEN_THE_LOGIN_PAGE = auto()
    OPEN_THE_START_AGAIN = auto()
    GIVE_UP = auto()


class WebLogin:
    """
    One try. Only the answer that Moodle made for it fits, and only until the try has ended. Its addresses can be opened
    several times.
    """

    def __init__(self, site: MoodleURL, wwwroot: str, launch_page: str, type_of_login: TypeOfLogin):
        """
        @param wwwroot: The address of the Moodle as it knows it, which is a part of its signature
        @param launch_page: Below the address of the site
        """
        self.site = site
        self.type_of_login = type_of_login
        self.launch_page = launch_page
        self.login_address = site.url_base + LOGIN_PAGE
        self._passport = secrets.token_hex(_PASSPORT_BYTES)
        register_secret(self._passport)
        # Without `confirmed`, Moodle redirects to the answer, and a browser does not show where to.
        query = {
            'service': 'moodle_mobile_app',
            'passport': self._passport,
            'urlscheme': 'moodlemobile',
            'confirmed': 1,
        }
        self.start_address = f'{site.url_base}{launch_page}?{urlencode(query)}'
        self._signatures = {
            hashlib.md5((scheme + wwwroot.partition('://')[2] + self._passport).encode()).hexdigest()
            for scheme in ('https://', 'http://')
        }
        self._has_ended = False
        self._was_login_page_opened = False
        self._was_start_opened_again = False

    @property
    def shows_an_error_first(self) -> bool:
        "launch.php does so to everybody who is not logged in, unless the site offers OAuth2."
        return self.type_of_login not in (TypeOfLogin.BROWSER, TypeOfLogin.EMBEDDED_BROWSER)

    def end(self) -> None:
        "After a success, or if the user gives up. No answer fits any more."
        self._has_ended = True

    def find_next_step(self, page: str | None) -> NextStep:
        """
        What a browser does that shows a page without an answer
        @param page: Its path below the address of the site. None for a page of another site
        """
        if page == self.launch_page:
            if self.shows_an_error_first and not self._was_login_page_opened:
                # Since Moodle 4.3 this error leaves a cookie, and the login page leads back to launch.php.
                self._was_login_page_opened = True
                return NextStep.OPEN_THE_LOGIN_PAGE
            return NextStep.GIVE_UP
        if page in _HOME_PAGES:
            if self._was_start_opened_again:
                return NextStep.GIVE_UP
            self._was_start_opened_again = True
            return NextStep.OPEN_THE_START_AGAIN
        return NextStep.WAIT

    def read_answer(self, answer: str) -> tuple[str, str | None]:
        """
        The parts of the answer are censored in all logs from now on.
        @return: The token, and the private token if Moodle gave one
        @raise WebAnswerError: It is no answer, a part is missing, or it was made for another try
        """
        # A browser may encode the signs of base64 when it copies the address.
        text = unquote(''.join(answer.split()))
        register_secret(text.partition('token=')[2])
        found = _ANSWER.fullmatch(text)
        if found is None:
            problem = WebAnswerProblem.INCOMPLETE if '://token=' in text else WebAnswerProblem.NO_ANSWER
            raise WebAnswerError(problem)
        try:
            parts = base64.b64decode(found['coded'], validate=True).decode('ascii').split(':::')
        except ValueError:
            raise WebAnswerError(WebAnswerProblem.INCOMPLETE) from None
        for part in parts:
            register_secret(part)
        signature, token, private_token = (*parts, None, None)[:3]
        if token is None or len(parts) > 3:
            raise WebAnswerError(WebAnswerProblem.INCOMPLETE)
        is_signed = any(hmac.compare_digest(signature.encode(), expected.encode()) for expected in self._signatures)
        if not is_signed or self._has_ended:
            raise WebAnswerError(WebAnswerProblem.OTHER_LOGIN)
        # A shortened answer can still be valid base64.
        if not _TOKEN.fullmatch(token) or (private_token is not None and not _PRIVATE_TOKEN.fullmatch(private_token)):
            raise WebAnswerError(WebAnswerProblem.INCOMPLETE)
        return token, private_token


def start_web_login(session: Session, site: MoodleURL) -> WebLogin:
    """
    Asks the Moodle, without a login, for its real address and its way to log in.
    @param site: As the user typed it
    @raise UnencryptedMoodleError: The user asked for https, and the Moodle offers only http.
    """
    if not isinstance(site, MoodleURL):
        raise ValueError('site must be a MoodleURL')
    config = _fetch_public_config(session, site)
    if not config.get('enablewebservices', 1) or not config.get('enablemobilewebservice', 1):
        raise NoWebServiceError()
    wwwroot = config.get('httpswwwroot') or config.get('wwwroot')
    if not isinstance(wwwroot, str):
        raise NoWebServiceError()
    try:
        real_site = MoodleService.parse_moodle_url(wwwroot)
    except ValueError:
        raise NoWebServiceError() from None
    if real_site.use_http and not site.use_http:
        raise UnencryptedMoodleError()
    if real_site.url_for_links == site.url_for_links:
        # It can have a user name and a password for the web server.
        real_site = site
    return WebLogin(
        real_site,
        wwwroot.rstrip('/'),
        _find_launch_page(config.get('launchurl'), wwwroot),
        _read_type_of_login(config.get('typeoflogin')),
    )


def _read_type_of_login(value: Any) -> TypeOfLogin:
    return next((type_ for type_ in TypeOfLogin if str(type_.value) == str(value)), TypeOfLogin.APP)


def _find_launch_page(launch_address: Any, wwwroot: str) -> str:
    below = wwwroot.rstrip('/') + '/'
    if isinstance(launch_address, str) and launch_address.startswith(below):
        page = launch_address.removeprefix(below)
        if _LAUNCH_PAGE_OF_A_SITE.fullmatch(page) and '..' not in page:
            return page
    return _LAUNCH_PAGE


def _fetch_public_config(session: Session, site: MoodleURL) -> dict[str, Any]:
    client = RequestHelper(session.config, session.opts, site, None)
    try:
        return client.fetch_public_config()
    except RequestRejectedError as error:
        # The Moodle has another address. Only its pages say which one.
        if error.error_code != 'redirecterrordetected':
            raise
        real_site = _find_real_site(client, site)
        if real_site is None:
            raise
    return RequestHelper(session.config, session.opts, real_site, None).fetch_public_config()


def _find_real_site(client: RequestHelper, site: MoodleURL) -> MoodleURL | None:
    status, location = client.fetch_redirect(LOGIN_PAGE)
    address = urljoin(site.url_base + LOGIN_PAGE, location)
    if status == HTTPStatus.OK or not address.endswith('/' + LOGIN_PAGE):
        return None
    try:
        real_site = MoodleService.parse_moodle_url(address.removesuffix(LOGIN_PAGE))
    except ValueError:
        return None
    if real_site.use_http and not site.use_http:
        raise UnencryptedMoodleError()
    return real_site


def log_in_with_web_answer(session: Session, web_login: WebLogin, answer: str) -> None:
    """
    @param answer: The address of the link on the last page, for example moodlemobile://token=...
    @raise WebAnswerError: Nothing is saved.
    """
    if not isinstance(web_login, WebLogin):
        raise ValueError('web_login must be a WebLogin')
    if not isinstance(answer, str):
        raise ValueError('answer must be a text')
    token, private_token = web_login.read_answer(answer)
    save_login(session, web_login.site, token, private_token)
    web_login.end()
