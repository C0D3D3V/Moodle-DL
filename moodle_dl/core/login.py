"""
Each way to log in ends with save_checked_login(). A way with a browser in between is in web_login.py, and nothing is
saved before its last step. After an error the old login is still complete.
"""

import logging
import re
from dataclasses import dataclass, field

from moodle_dl.censoring import register_secret
from moodle_dl.core.public_settings import LONGEST_NAME, plain_text
from moodle_dl.core.session import Session
from moodle_dl.error_text import describe_error
from moodle_dl.failures import RefusedTokenError, RunFailureKind, classify_failed_run, is_fault_of_one_function
from moodle_dl.moodle.cookie_file import remove_cookies_of
from moodle_dl.moodle.core_handler import CoreHandler
from moodle_dl.moodle.hosts import is_same_account, is_same_moodle
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import (
    BadStatusError,
    NoWebServiceError,
    RequestHelper,
    RequestRejectedError,
)
from moodle_dl.types import MoodleURL

TOKEN = re.compile('[A-Za-z0-9]{32}')


@dataclass(frozen=True)
class CheckedLogin:
    "Works, but is not saved yet"

    site: MoodleURL
    token: str = field(repr=False)
    private_token: str | None = field(repr=False)
    user_id: int
    version_of_the_moodle: int
    # False if the Moodle could not tell it, and the user id is the one of the config
    is_account_confirmed: bool
    # One line, empty if the Moodle does not tell it
    full_name: str = ''


class OldCookiesError(Exception):
    "The cookies of another account could not be removed, so the new login was not saved. See save_checked_login()."

    def __init__(self, login: CheckedLogin, error: OSError):
        super().__init__(
            'The new login has not been saved, because the cookies of the login before could not be deleted:'
            f' {describe_error(error)}\nClose other programs that use this folder, then log in again.'
        )
        self.login = login
        self.details = describe_error(error)


def log_in_with_password(session: Session, site: MoodleURL, username: str, password: str) -> None:
    "Raises the errors of the request, see classify_failed_login()."
    save_checked_login(session, check_password(session, site, username, password))


def check_password(session: Session, site: MoodleURL, username: str, password: str) -> CheckedLogin:
    "Saves nothing. Moodle answers an empty name like a wrong one."
    _check_site(site)
    _check_text('username', username)
    _check_text('password', password)
    token, private_token = MoodleService(session.config, session.opts).obtain_login_token(username, password, site)
    return check_token(session, site, token, private_token)


def is_complete_token(token: str) -> bool:
    return TOKEN.fullmatch(token) is not None


def save_login(session: Session, site: MoodleURL, token: str, private_token: str | None = None) -> None:
    """
    Asks the Moodle first whose token it is, and then saves everything in one write. Without a private token the saved
    one stays only if it belongs to the same token: Moodle does not send it again to a browser that is logged in.
    @raise RefusedTokenError: Nothing is saved.
    @raise OldCookiesError: Nothing is saved, and save_checked_login() can try it again.
    """
    save_checked_login(session, check_token(session, site, token, private_token))


def check_token(session: Session, site: MoodleURL, token: str, private_token: str | None = None) -> CheckedLogin:
    """
    Asks the Moodle whose token it is, and saves nothing.
    @raise RefusedTokenError: The Moodle does not know it.
    """
    _check_site(site)
    if not isinstance(token, str) or not token:
        raise ValueError('token must be a text that is not empty')
    if private_token is not None:
        _check_text('private_token', private_token)
    register_secret(token)
    return _check_login(session, site, token, private_token)


def is_of_another_account(session: Session, login: CheckedLogin) -> bool:
    "False if the config does not know whose the login before was."
    saved_user_id = session.config.get_property_or('userid')
    try:
        saved_site = session.config.get_moodle_URL()
    except ValueError:
        return False
    if saved_user_id is None:
        return False
    return not is_same_account(saved_site, saved_user_id, login.site, login.user_id)


def save_checked_login(session: Session, login: CheckedLogin) -> None:
    """
    If the account is another one than before, its cookies are removed first, so that no file is loaded with it.
    @raise OldCookiesError: Nothing is saved.
    """
    moodles_to_leave = _find_moodles_of_another_account(session, login)
    try:
        _remove_cookies(session, moodles_to_leave)
    except OSError as error:
        raise OldCookiesError(login, error) from None
    session.config.save_login(login.site, login.token, login.private_token, login.user_id, login.version_of_the_moodle)
    _remove_late_cookies(session, moodles_to_leave)


def _find_moodles_of_another_account(session: Session, login: CheckedLogin) -> tuple[MoodleURL, ...]:
    """
    @return: The Moodles that can have cookies of somebody else. Also if nobody knows whose the saved login is. None
        for a new login of the same account
    """
    try:
        saved_site = session.config.get_moodle_URL()
    except ValueError:
        return (login.site,)
    saved_user_id = session.config.get_property_or('userid')
    is_same_user = login.is_account_confirmed and is_same_account(saved_site, saved_user_id, login.site, login.user_id)
    is_same_token = session.config.get_property_or('token') == login.token
    if is_same_token or is_same_user:
        return ()
    return saved_site, login.site


def _remove_cookies(session: Session, moodles: tuple[MoodleURL, ...]) -> None:
    for moodle in moodles:
        remove_cookies_of(moodle, session.config.get_misc_files_path())


def _remove_late_cookies(session: Session, moodles: tuple[MoodleURL, ...]) -> None:
    """
    A run that goes on in another thread or program can have saved cookies before the login changed. What it saves
    later, it removes itself, see CookieHandler.
    """
    try:
        _remove_cookies(session, moodles)
    except OSError as error:
        logging.error('Cookies of the login before could not be removed: %s', describe_error(error))


def _check_login(session: Session, site: MoodleURL, token: str, private_token: str | None) -> CheckedLogin:
    client = RequestHelper(session.config, session.opts, site, token)
    client.keeps_encryption = True
    try:
        account = CoreHandler(client).fetch_account()
        return CheckedLogin(
            site,
            token,
            private_token,
            account.user_id,
            account.version_of_the_moodle,
            is_account_confirmed=True,
            full_name=plain_text(account.full_name, LONGEST_NAME),
        )
    except (RequestRejectedError, NoWebServiceError, BadStatusError) as error:
        if classify_failed_run(error) is RunFailureKind.LOGIN:
            raise RefusedTokenError from None
        user_id, version = _get_account_of(session, site)
        if user_id is None or not is_fault_of_one_function(error):
            raise
        return CheckedLogin(site, token, private_token, user_id, version, is_account_confirmed=False)


def _get_account_of(session: Session, site: MoodleURL) -> tuple[int, int] | tuple[None, None]:
    try:
        is_same = is_same_moodle(session.config.get_moodle_URL(), site)
    except ValueError:
        return None, None
    return session.config.get_userid_and_version() if is_same else (None, None)


def log_out(session: Session) -> bool:
    """
    Removes the login and the cookies of the Moodle from this computer. The address, the settings and all files stay.
    The token stays valid at the Moodle, because the app on the phone uses the same one.
    @return: False if nobody was logged in. Cookies that a run left behind when it was killed are removed also then.
    @raise OSError: The login is still complete.
    """
    try:
        moodles = (session.config.get_moodle_URL(),)
    except ValueError:
        moodles = ()
    if not session.config.get_property_or('token'):
        _remove_late_cookies(session, moodles)
        return False
    _remove_cookies(session, moodles)
    session.config.remove_login()
    _remove_late_cookies(session, moodles)
    return True


def _check_site(site: MoodleURL) -> None:
    if not isinstance(site, MoodleURL):
        raise ValueError('site must be a MoodleURL')


def _check_text(parameter: str, value: str) -> None:
    if not isinstance(value, str):
        raise ValueError(f'{parameter} must be a text')
