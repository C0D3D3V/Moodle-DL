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
from urllib.parse import unquote, urlencode, urljoin, urlsplit

from moodle_dl.censoring import register_secret
from moodle_dl.core.login import save_login
from moodle_dl.core.session import Session
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import (
    NoWebServiceError,
    RequestHelper,
    RequestRejectedError,
    UnencryptedMoodleError,
)
from moodle_dl.types import MoodleURL

LOGIN_PAGE = 'login/index.php'
_LAUNCH_PAGE = 'admin/tool/mobile/launch.php'
# Sites can rename the folder `admin`.
_LAUNCH_PAGE_OF_A_SITE = re.compile(r'[\w.-]+(/[\w.-]+)*/tool/mobile/launch\.php')
# Where Moodle leads to after a login that has lost its target. The second ones are shown only after a login.
_HOME_PAGES = frozenset({'', 'index.php'})
_HOME_PAGES_OF_USERS = frozenset({'my/', 'my/index.php', 'my/courses.php'})
# Otherwise a login that leads in a circle would never end.
_MOST_STEPS = 8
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
    # The user can try it once more there, but it will probably not work.
    GIVE_UP_AT_THE_LOGIN_PAGE = auto()
    GIVE_UP = auto()


class WebLogin:
    """
    One try. Only the answer that Moodle made for it fits, and only until the try has ended. Its addresses can be opened
    several times.
    """

    def __init__(
        self,
        site: MoodleURL,
        wwwroot: str,
        launch_page: str,
        type_of_login: TypeOfLogin,
        may_be_unencrypted: bool = False,
    ):
        """
        @param wwwroot: The address of the Moodle as it knows it, which is a part of its signature
        @param launch_page: Below the address of the site
        @param may_be_unencrypted: The user typed http, so pages without encryption can be opened.
        """
        self.site = site
        self._wwwroot = wwwroot
        self.type_of_login = type_of_login
        self.launch_page = launch_page
        self.may_be_unencrypted = may_be_unencrypted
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
        self._steps = 0
        self._was_start_opened_again = False

    @property
    def shows_an_error_first(self) -> bool:
        "launch.php does so to everybody who is not logged in, unless the site offers OAuth2."
        return self.type_of_login not in (TypeOfLogin.BROWSER, TypeOfLogin.EMBEDDED_BROWSER)

    def start_again(self) -> 'WebLogin':
        "@return: A new try at the same Moodle, without asking it again. The answer of this one does not fit there."
        self.end()
        return WebLogin(self.site, self._wwwroot, self.launch_page, self.type_of_login, self.may_be_unencrypted)

    def end(self) -> None:
        "After a success, or if the user gives up. No answer fits any more."
        self._has_ended = True

    def find_next_step(self, page: str | None, is_logged_in: bool) -> NextStep:
        """
        What a browser does that shows a page without an answer. As long as nobody is logged in, the user can move
        freely on the pages of the Moodle.
        @param page: Its path below the address of the site. None for a page of another site
        @param is_logged_in: The page offers to log out.
        """
        step = self._choose_next_step(page, is_logged_in or page in _HOME_PAGES_OF_USERS)
        if step in (NextStep.WAIT, NextStep.GIVE_UP):
            return step
        self._steps += 1
        return step if self._steps <= _MOST_STEPS else NextStep.GIVE_UP

    def _choose_next_step(self, page: str | None, is_logged_in: bool) -> NextStep:
        if page == self.launch_page:
            if not self.shows_an_error_first:
                return NextStep.GIVE_UP
            # Since Moodle 4.3 this error leaves a cookie, and a login on any page then leads back to launch.php.
            # If somebody is logged in, one more login ends here too, for example with the second factor of Moodle.
            if is_logged_in or self._was_start_opened_again:
                return NextStep.GIVE_UP_AT_THE_LOGIN_PAGE
            return NextStep.OPEN_THE_LOGIN_PAGE
        if is_logged_in and page in _HOME_PAGES | _HOME_PAGES_OF_USERS:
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
    if any(str(config.get(switch, 1)) in ('0', 'False') for switch in ('enablewebservices', 'enablemobilewebservice')):
        raise NoWebServiceError()
    wwwroot = config.get('httpswwwroot') or config.get('wwwroot')
    real_site = _parse_address_of_a_server(wwwroot) if isinstance(wwwroot, str) else None
    if real_site is None:
        raise NoWebServiceError()
    if real_site.use_http and not site.use_http:
        raise UnencryptedMoodleError()
    return WebLogin(
        _keep_password_of_the_web_server(site, real_site),
        wwwroot.rstrip('/'),
        _find_launch_page(config.get('launchurl'), wwwroot),
        _read_type_of_login(config.get('typeoflogin')),
        may_be_unencrypted=site.use_http,
    )


def _parse_address_of_a_server(address: str) -> MoodleURL | None:
    "None also with a user name, because https://moodle.example@evil.example looks like the first one."
    try:
        site = MoodleService.parse_moodle_url(address)
    except ValueError:
        return None
    return None if '@' in site.domain else site


def _keep_password_of_the_web_server(typed: MoodleURL, real: MoodleURL) -> MoodleURL:
    user, at_sign, _ = typed.domain.rpartition('@')
    if not at_sign or _host_and_port(typed) != _host_and_port(real):
        return real
    return MoodleURL(real.use_http, f'{user}@{real.domain}', real.path)


def _host_and_port(site: MoodleURL) -> tuple[str | None, int | None]:
    "@return: The port is None if it is the one of the scheme."
    parts = urlsplit(site.url_base)
    return parts.hostname, None if parts.port == (80 if site.use_http else 443) else parts.port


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
    if status == HTTPStatus.OK:
        return None
    real_site = _parse_address_of_a_server(address.removesuffix(LOGIN_PAGE))
    if real_site is None:
        return None
    # If only the scheme is wrong, Moodle leads to its home page. Every other page can belong to something else.
    has_only_another_scheme = (_host_and_port(real_site), real_site.path) == (_host_and_port(site), site.path)
    return real_site if address.endswith('/' + LOGIN_PAGE) or has_only_another_scheme else None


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
