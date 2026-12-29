"""
Each way to log in ends with save_login(). A way with a browser in between is in web_login.py, and nothing is saved
before its last step. After an error the old login is still complete.
"""

import logging
from dataclasses import dataclass

from moodle_dl.censoring import register_secret
from moodle_dl.core.session import Session
from moodle_dl.error_text import describe_error
from moodle_dl.moodle.cookie_handler import remove_cookies_of
from moodle_dl.moodle.core_handler import CoreHandler
from moodle_dl.moodle.error_answers import CODES_FOR_THE_BROWSER, CODES_OF_A_REFUSED_LOGIN, CODES_OF_MAINTENANCE
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError
from moodle_dl.types import MoodleURL


class RefusedTokenError(ValueError):
    def __init__(self) -> None:
        super().__init__('Moodle does not accept this token. It may have expired. Log in another way to get a new one.')


@dataclass(frozen=True)
class Account:
    user_id: int
    version_of_the_moodle: int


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
    After a login as somebody else, the cookies of the person before are removed, as in log_out().
    @raise RefusedTokenError: Nothing is saved.
    """
    _check_site(site)
    if not isinstance(token, str) or not token:
        raise ValueError('token must be a text that is not empty')
    if private_token is not None:
        _check_text('private_token', private_token)
    register_secret(token)
    account = _fetch_account(session, site, token)
    moodles_to_leave = _find_moodles_of_another_account(session, site, token, account)
    session.config.save_login(site, token, private_token, account.user_id, account.version_of_the_moodle)
    for moodle in moodles_to_leave:
        try:
            remove_cookies_of(moodle, session.config.get_misc_files_path())
        except OSError as error:
            logging.error('The cookies of the login before could not be removed: %s', describe_error(error))


def _find_moodles_of_another_account(
    session: Session, site: MoodleURL, token: str, account: Account
) -> tuple[MoodleURL, ...]:
    """
    @return: The Moodles that can have cookies of somebody else. Also if the config does not say whose the saved login
        is. None for a new login of the same account
    """
    try:
        saved_site = session.config.get_moodle_URL()
    except ValueError:
        return (site,)
    saved_user_id = session.config.get_property_or('userid')
    is_same_user = str(saved_user_id) == str(account.user_id) and saved_site.url_for_links == site.url_for_links
    is_same_token = session.config.get_property_or('token') == token
    return () if is_same_user or is_same_token else (saved_site, site)


def _fetch_account(session: Session, site: MoodleURL, token: str) -> Account:
    client = RequestHelper(session.config, session.opts, site, token)
    client.keeps_encryption = True
    try:
        return Account(*CoreHandler(client).fetch_userid_and_version())
    except RequestRejectedError as error:
        code = str(error.error_code)
        if code in CODES_OF_A_REFUSED_LOGIN:
            raise RefusedTokenError from None
        # Some Moodles have a fault in this function, and their users write both into config.json by hand.
        user_id, version = session.config.get_userid_and_version()
        is_known = user_id is not None and session.config.get_moodle_URL().url_base == site.url_base
        if not is_known or code in CODES_FOR_THE_BROWSER | CODES_OF_MAINTENANCE:
            raise
        return Account(user_id, version)


def log_out(session: Session) -> bool:
    """
    Removes the login and the cookies of the Moodle from this computer. The address, the settings and all files stay.
    The token stays valid at the Moodle, because the app on the phone uses the same one.
    @return: False if nobody was logged in. Then nothing is changed.
    @raise OSError: The login is still complete.
    """
    if not session.config.get_property_or('token'):
        return False
    remove_cookies_of(session.config.get_moodle_URL(), session.config.get_misc_files_path())
    session.config.remove_login()
    return True


def _check_site(site: MoodleURL) -> None:
    if not isinstance(site, MoodleURL):
        raise ValueError('site must be a MoodleURL')


def _check_text(parameter: str, value: str) -> None:
    if not isinstance(value, str):
        raise ValueError(f'{parameter} must be a text')
