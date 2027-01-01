"""
Each way to log in ends with save_checked_login(). A way with a browser in between is in web_login.py, and nothing is
saved before its last step. After an error the old login is still complete.
"""

import logging
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from moodle_dl.censoring import register_secret
from moodle_dl.core.moved_folder import find_misc_files_folder
from moodle_dl.core.moved_moodle import find_file_of, find_noted_address
from moodle_dl.core.public_settings import LONGEST_NAME, plain_text
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import SiteCheckError, find_moodle
from moodle_dl.error_text import describe_error
from moodle_dl.failures import RefusedTokenError, is_fault_of_one_function
from moodle_dl.moodle.cookie_file import remove_cookies_of
from moodle_dl.moodle.core_handler import CoreHandler
from moodle_dl.moodle.error_answers import REFUSED_ACCESS, UNKNOWN_TOKEN
from moodle_dl.moodle.hosts import is_same_account, is_same_moodle
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import (
    BadStatusError,
    NoWebServiceError,
    RequestHelper,
    RequestRejectedError,
)
from moodle_dl.run_options import use_saved_run_options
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
    # Where the Moodle was before, if the user says that it has moved. The next run gives the archive the new address.
    moved_from: MoodleURL | None = None


class OldCookiesError(Exception):
    "The cookies of another account could not be removed, so the new login was not saved. See save_checked_login()."

    def __init__(self, login: CheckedLogin, error: OSError):
        super().__init__(
            'The new login has not been saved, because the cookies of the login before could not be deleted:'
            f' {describe_error(error)}\nClose other programs that use this folder, then log in again.'
        )
        self.login = login
        self.details = describe_error(error)


def check_password(session: Session, site: MoodleURL, username: str, password: str) -> CheckedLogin:
    """
    Saves nothing. Moodle answers an empty name like a wrong one. Raises the errors of the request, see
    classify_failed_login().
    """
    _check_site(site)
    _check_text('username', username)
    _check_text('password', password)
    token, private_token = MoodleService(session.config, session.opts).obtain_login_token(username, password, site)
    return check_token(session, site, token, private_token)


def is_complete_token(token: str) -> bool:
    return TOKEN.fullmatch(token) is not None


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


def find_former_moodle(session: Session, login: CheckedLogin) -> MoodleURL | None:
    """
    @return: Where the files in the folder are from, if the user has to say whether his Moodle has moved from there to
        the address of the login. None if there is no such question, and then is_of_another_account() counts
    """
    try:
        saved_site = session.config.get_moodle_URL()
    except ValueError:
        return None
    if is_same_moodle(login.site, saved_site) or has_another_user_id(session, login):
        return None
    site_of_files = _find_site_of_files(session, saved_site)
    try:
        can_have_moved = find_file_of(session, site_of_files) is not None and find_file_of(session, login.site) is None
    except sqlite3.Error as error:
        logging.debug('Nobody knows whose files the folder has, so the user is asked: %s', error)
        can_have_moved = True
    return site_of_files if can_have_moved and not is_same_moodle(login.site, site_of_files) else None


def _find_site_of_files(session: Session, saved_site: MoodleURL, may_ask_database: bool = True) -> MoodleURL:
    """
    @param may_ask_database: It can be busy for seconds.
    @return: The address that is noted for the next run, or the saved one if no move waits
    """
    noted_site = find_noted_address(session.config)
    if noted_site is None:
        return saved_site
    if not may_ask_database:
        return noted_site
    try:
        # The last run can have moved the files and ended before it could remove the note.
        return saved_site if find_file_of(session, noted_site) is None else noted_site
    except sqlite3.Error:
        return noted_site


def has_another_user_id(session: Session, login: CheckedLogin) -> bool:
    "Then it is another account, also if the Moodle has moved: a move keeps the ids."
    saved_user_id = session.config.get_property_or('userid')
    return saved_user_id is not None and str(saved_user_id) != str(login.user_id)


def leads_to_login(session: Session, former_site: MoodleURL, login: CheckedLogin) -> bool:
    "Whether the server at the former address itself says that its Moodle is at the one of the login now"
    return _leads_to(session, former_site, login.site)


def is_of_another_account(session: Session, login: CheckedLogin) -> bool:
    "False if nobody knows it, see _is_of_the_same_account()."
    return _is_of_the_same_account(session, login) is False


def _is_of_the_same_account(session: Session, login: CheckedLogin, may_ask: bool = True) -> bool | None:
    """
    @param may_ask: Whether the saved address is asked, without a login, if only the address is another one: the Moodle
        can have moved.
    @return: None if nobody knows it: a log out removes the user, and a Moodle can be unable to confirm the account.
    """
    saved_user_id = session.config.get_property_or('userid')
    has_same_token = session.config.get_property_or('token') == login.token
    try:
        saved_site = session.config.get_moodle_URL()
    except ValueError:
        return None
    if has_another_user_id(session, login):
        return False
    if login.moved_from is not None:
        return True
    if saved_user_id is None:
        return True if has_same_token else None
    noted_site = find_noted_address(session.config)
    if noted_site is not None and is_same_account(noted_site, saved_user_id, login.site, login.user_id):
        # The user takes back that his Moodle has moved, before a run has changed the archive.
        return True
    if is_same_account(saved_site, saved_user_id, login.site, login.user_id):
        return True if has_same_token or login.is_account_confirmed else None
    if not login.is_account_confirmed:
        return False
    # Another Moodle can have a user with the same id. But it does not know the random token of this one.
    return has_same_token or (may_ask and _leads_to(session, saved_site, login.site))


def _leads_to(session: Session, saved_site: MoodleURL, new_site: MoodleURL) -> bool:
    "Whether the server at the saved address itself says that its Moodle is at the new one now"
    try:
        found = find_moodle(session, saved_site.url_base, allow_http=saved_site.use_http)
    except SiteCheckError:
        return False
    return is_same_moodle(found.site_check.site, new_site)


def save_checked_login(session: Session, login: CheckedLogin) -> None:
    """
    If the account is another one than before, its cookies are removed first, so that no file is loaded with it. Without
    a private token the saved one stays only if it belongs to the same token: Moodle does not send it again to a browser
    that is logged in. Servers without encryption that somebody else has allowed get no token of this account.
    @raise OldCookiesError: Nothing is saved.
    """
    # What asks the Moodle or the database comes before the block, where other programs wait for the file.
    saved_account = _read_saved_account(session)
    is_same_account_as_saved = _has_permissions(session) and _is_of_the_same_account(session, login)
    site_of_files = _find_saved_site_of_files(session)
    cookie_folder = _CookieFolder(session)
    with session.config.in_one_write(may_replace_damaged_file=True):
        if _read_saved_account(session) != saved_account:
            # Another program has changed it in the meantime.
            is_same_account_as_saved = _is_of_the_same_account(session, login, may_ask=False)
            site_of_files = _find_saved_site_of_files(session, may_ask_database=False)
        moodles_to_leave = _find_moodles_of_another_account(session, login)
        has_foreign_permissions = _has_permissions(session) and is_same_account_as_saved is not True
        try:
            _remove_cookies(cookie_folder.path(), moodles_to_leave)
        except OSError as error:
            raise OldCookiesError(login, error) from None
        _note_move(session, login, site_of_files)
        session.config.save_login(
            login.site, login.token, login.private_token, login.user_id, login.version_of_the_moodle
        )
        if has_foreign_permissions:
            session.config.withdraw_servers_allowed_without_encryption()
    use_saved_run_options(session.opts, session.config)
    if has_foreign_permissions:
        session.opts.send_token_unencrypted_to = []
        logging.warning(
            'No server without encryption is allowed any more to get the key to your account, because another account'
            ' can have allowed it.'
        )
    _remove_late_cookies(session, moodles_to_leave)


def _find_saved_site_of_files(session: Session, may_ask_database: bool = True) -> MoodleURL | None:
    "@return: Where the files in the folder are from, None without a saved address"
    try:
        saved_site = session.config.get_moodle_URL()
    except ValueError:
        return None
    return _find_site_of_files(session, saved_site, may_ask_database)


def _note_move(session: Session, login: CheckedLogin, site_of_files: MoodleURL | None) -> None:
    "In the write of the login, so that neither of the two is saved without the other"
    if login.moved_from is not None:
        session.config.set_property('moodle_moved_from', login.moved_from.url_for_links)
        return
    try:
        saved_site = session.config.get_moodle_URL()
    except ValueError:
        return
    if not is_same_moodle(saved_site, login.site):
        noted_site = find_noted_address(session.config)
        if noted_site is None or not _has_only_another_spelling(session, noted_site, login):
            session.config.remove_property('moodle_moved_from')
    elif _has_only_another_spelling(session, saved_site, login):
        if site_of_files.url_for_links == login.site.url_for_links:
            site_of_files = saved_site
        session.config.set_property('moodle_moved_from', site_of_files.url_for_links)


def _has_only_another_spelling(session: Session, site: MoodleURL, login: CheckedLogin) -> bool:
    "Only the scheme or `www.` is another one, so the archive follows, and nobody has to be asked."
    return (
        is_same_moodle(site, login.site)
        and site.url_for_links != login.site.url_for_links
        and not has_another_user_id(session, login)
    )


def _read_saved_account(session: Session) -> dict:
    "With everything that decides whether its permissions stay"
    return session.config.get_properties(
        (
            'moodle_domain',
            'moodle_path',
            'use_http',
            'token',
            'userid',
            'moodle_moved_from',
            'send_token_unencrypted_to',
        )
    )


def _has_permissions(session: Session) -> bool:
    "Of somebody who was logged in. Before the first login, they are of the user who logs in now."
    has_permissions = (
        session.config.get_property_or('send_token_unencrypted_to') or session.opts.send_token_unencrypted_to
    )
    was_somebody_logged_in = any(
        session.config.get_property_or(name) is not None for name in ('moodle_domain', 'token', 'userid')
    )
    return bool(has_permissions) and was_somebody_logged_in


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


class _CookieFolder:
    "In a copy, config.json can still name the first folder, and its login stays. Only the database can tell that."

    def __init__(self, session: Session):
        self._session = session
        self._setting = self._read_setting()
        self._folder = str(find_misc_files_folder(session))

    def path(self) -> str:
        "Without the database, so that it can be used in a write of the config"
        is_changed = self._read_setting() != self._setting
        return str(self._session.config.get_misc_files_path()) if is_changed else self._folder

    def _read_setting(self) -> Any:
        return self._session.config.get_property_or('misc_files_path')


def _remove_cookies(folder: str, moodles: tuple[MoodleURL, ...]) -> None:
    for moodle in moodles:
        remove_cookies_of(moodle, folder)


def _remove_late_cookies(session: Session, moodles: tuple[MoodleURL, ...]) -> None:
    """
    A run that goes on in another thread or program can have saved cookies before the login changed. What it saves
    later, it removes itself, see CookieHandler.
    """
    try:
        _remove_cookies(str(find_misc_files_folder(session)), moodles)
    except OSError as error:
        logging.error('Cookies of the login before could not be removed: %s', describe_error(error))


def _check_login(session: Session, site: MoodleURL, token: str, private_token: str | None) -> CheckedLogin:
    client = RequestHelper(session.config, session.opts, site, token)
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
        if isinstance(error, RequestRejectedError) and error.error_code in (UNKNOWN_TOKEN, REFUSED_ACCESS):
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
    cookie_folder = _CookieFolder(session)
    with session.config.in_one_write(may_replace_damaged_file=True):
        try:
            moodles = (session.config.get_moodle_URL(),)
        except ValueError:
            moodles = ()
        was_logged_in = bool(session.config.get_property_or('token'))
        if was_logged_in:
            _remove_cookies(cookie_folder.path(), moodles)
            session.config.remove_login()
    # The next login must not go on with a weaker check of the connection that is withdrawn in the file.
    use_saved_run_options(session.opts, session.config)
    _remove_late_cookies(session, moodles)
    return was_logged_in


def _check_site(site: MoodleURL) -> None:
    if not isinstance(site, MoodleURL):
        raise ValueError('site must be a MoodleURL')


def _check_text(parameter: str, value: str) -> None:
    if not isinstance(value, str):
        raise ValueError(f'{parameter} must be a text')
