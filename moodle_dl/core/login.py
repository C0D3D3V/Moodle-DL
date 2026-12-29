"""
Each way to log in ends with save_login(). A way with a browser in between is in web_login.py, and nothing is saved
before its last step. After an error the old login is still complete.
"""

import logging
from dataclasses import dataclass, field

from moodle_dl.censoring import register_secret
from moodle_dl.core.moved_folder import find_misc_files_folder
from moodle_dl.core.session import Session
from moodle_dl.error_text import describe_error
from moodle_dl.failures import RunFailureKind, classify_failed_run, is_fault_of_one_function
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


class RefusedTokenError(ValueError):
    def __init__(self) -> None:
        super().__init__('Moodle does not accept this token. It may have expired. Log in another way to get a new one.')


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
    "Raises the errors of the request, see classify_failed_login(). Moodle answers an empty name like a wrong one."
    _check_site(site)
    _check_text('username', username)
    _check_text('password', password)
    token, private_token = MoodleService(session.config, session.opts).obtain_login_token(username, password, site)
    save_login(session, site, token, private_token)


def save_login(session: Session, site: MoodleURL, token: str, private_token: str | None = None) -> None:
    """
    Asks the Moodle first whose token it is, and then saves everything in one write. Without a private token the saved
    one stays only if it belongs to the same token: Moodle does not send it again to a browser that is logged in.
    @raise RefusedTokenError: Nothing is saved.
    @raise OldCookiesError: Nothing is saved, and save_checked_login() can try it again.
    """
    _check_site(site)
    if not isinstance(token, str) or not token:
        raise ValueError('token must be a text that is not empty')
    if private_token is not None:
        _check_text('private_token', private_token)
    register_secret(token)
    save_checked_login(session, _check_login(session, site, token, private_token))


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
    # In a copy, config.json can still name the first folder, and its login stays.
    folder = str(find_misc_files_folder(session))
    for moodle in moodles:
        remove_cookies_of(moodle, folder)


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
        user_id, version = CoreHandler(client).fetch_userid_and_version()
        return CheckedLogin(site, token, private_token, user_id, version, is_account_confirmed=True)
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
