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
from dataclasses import replace
from enum import Enum, auto
from urllib.parse import unquote, urlencode

from moodle_dl.censoring import register_secret
from moodle_dl.core.login import TOKEN, CheckedLogin, check_token, save_checked_login
from moodle_dl.core.public_settings import IdentityProvider, TypeOfLogin
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import LOGIN_PAGE, SiteCheck

LOGOUT_PAGE = 'login/logout.php'
# Where Moodle leads to after a login that has lost its target. The second ones are shown only after a login.
_HOME_PAGES = frozenset({'', 'index.php'})
_HOME_PAGES_OF_USERS = frozenset({'my/', 'my/index.php', 'my/courses.php'})
# Otherwise a login that leads in a circle would never end.
_MOST_STEPS = 8
_PASSPORT_BYTES = 16
_ANSWER = re.compile(r'[a-z][a-z0-9+.-]*://token=(?P<coded>[a-z0-9+/]+={0,2})/?(#.*)?', re.IGNORECASE)
_BEGINNING_OF_AN_ANSWER = re.compile(r'[a-z][a-z0-9+.-]*://token=[a-z0-9+/=\s]*(#.*)?', re.IGNORECASE)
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

    def __init__(self, site_check: SiteCheck, provider: IdentityProvider | None = None):
        self._site_check = site_check
        self._provider = provider
        site = site_check.site
        self.site = site
        self.type_of_login = site_check.type_of_login
        self.launch_page = site_check.launch_page
        self.may_be_unencrypted = site_check.may_be_unencrypted
        self.login_address = site.url_base + LOGIN_PAGE
        # Moodle asks there once more.
        self.logout_address = site.url_base + LOGOUT_PAGE
        self._passport = secrets.token_hex(_PASSPORT_BYTES)
        register_secret(self._passport)
        # Without `confirmed`, Moodle redirects to the answer, and a browser does not show where to.
        query = {
            'service': 'moodle_mobile_app',
            'passport': self._passport,
            'urlscheme': 'moodlemobile',
            'confirmed': 1,
        }
        if provider is not None:
            query['oauthsso'] = provider.oauth_id
        self.start_address = f'{site.url_base}{self.launch_page}?{urlencode(query)}'
        self._signatures = {
            hashlib.md5((scheme + site_check.wwwroot.partition('://')[2] + self._passport).encode()).hexdigest()
            for scheme in ('https://', 'http://')
        }
        self._has_ended = False
        self._steps = 0
        self._was_start_opened_again = False

    @property
    def shows_an_error_first(self) -> bool:
        "launch.php does so to everybody who is not logged in, unless the site offers OAuth2."
        return self._provider is None and self.type_of_login not in (TypeOfLogin.BROWSER, TypeOfLogin.EMBEDDED_BROWSER)

    def start_again(self, may_be_unencrypted: bool | None = None) -> 'WebLogin':
        """
        @param may_be_unencrypted: What the user has decided, None for no change
        @return: A new try at the same Moodle, without asking it again. The answer of this one does not fit there.
        """
        self.end()
        if may_be_unencrypted is None:
            return WebLogin(self._site_check, self._provider)
        return WebLogin(replace(self._site_check, may_be_unencrypted=may_be_unencrypted), self._provider)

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
        if not TOKEN.fullmatch(token) or (private_token is not None and not _PRIVATE_TOKEN.fullmatch(private_token)):
            raise WebAnswerError(WebAnswerProblem.INCOMPLETE)
        return token, private_token


def looks_like_an_answer(text: str) -> bool:
    "Also if it is not complete. A text with something else around it is none."
    return _BEGINNING_OF_AN_ANSWER.fullmatch(unquote(text.strip())) is not None


def start_web_login(site_check: SiteCheck, provider: IdentityProvider | None = None) -> WebLogin:
    """
    Asks nobody, check_site() has done that. If the Moodle hides its settings, the login can still work.
    @param provider: Its page opens in place of the login page. One of `site_check.providers`
    """
    if not isinstance(site_check, SiteCheck):
        raise ValueError('site_check must be a SiteCheck')
    if provider is not None and provider not in site_check.providers:
        raise ValueError('provider must be one of the Moodle')
    return WebLogin(site_check, provider)


def log_in_with_web_answer(session: Session, web_login: WebLogin, answer: str) -> None:
    """
    @param answer: The address of the link on the last page, for example moodlemobile://token=...
    @raise WebAnswerError: Nothing is saved.
    """
    save_checked_login(session, check_web_answer(session, web_login, answer))
    web_login.end()


def check_web_answer(session: Session, web_login: WebLogin, answer: str) -> CheckedLogin:
    "Saves nothing, and the same answer can be checked again until the caller ends the login."
    if not isinstance(web_login, WebLogin):
        raise ValueError('web_login must be a WebLogin')
    if not isinstance(answer, str):
        raise ValueError('answer must be a text')
    token, private_token = web_login.read_answer(answer)
    return check_token(session, web_login.site, token, private_token)
