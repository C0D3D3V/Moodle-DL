"The work of the login page. Each result comes as a signal, and nothing is saved before the page has asked everything."

import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import Signal

from moodle_dl.config import ConfigHelper
from moodle_dl.core.login import (
    CheckedLogin,
    OldCookiesError,
    find_former_moodle,
    is_of_another_account,
    leads_to_login,
    save_checked_login,
)
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import CheckStoppedError, SiteCheckError, find_moodle
from moodle_dl.core.web_login import WebAnswerError
from moodle_dl.error_text import describe_error
from moodle_dl.failures import LoginFailureKind, classify_failed_login
from moodle_dl.gui.browser_check import find_browser_fault
from moodle_dl.gui.workers import AsyncWorker
from moodle_dl.types import MoodleDlOpts


class FindMoodleWorker(AsyncWorker):
    # With the FoundMoodle
    moodle_found = Signal(object)
    # With the SiteCheckError
    check_failed = Signal(object)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, address: str, allow_http: bool) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self.address = address
        self.allow_http = allow_http
        self._has_to_stop = threading.Event()

    def leave(self) -> None:
        self._has_to_stop.set()

    async def do_work(self) -> None:
        session = Session(self.opts, self.config)
        try:
            found = find_moodle(session, self.address, allow_http=self.allow_http, has_to_stop=self._has_to_stop.is_set)
            self.moodle_found.emit(found)
        except SiteCheckError as error:
            logging.info('No login at this address: %s', error.kind.name)
            self.check_failed.emit(error)
        except CheckStoppedError:
            logging.debug('The user does not wait for the check of the address any more')


class _LoginEndingWorker(AsyncWorker):
    login_successful = Signal()
    # Nothing was saved. With the OldCookiesError
    old_cookies_left = Signal(object)
    # Nothing was saved. With the LoginFailureKind and the error
    login_failed = Signal(object, object)

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts

    async def do_work(self) -> None:
        try:
            self._log_in(Session(self.opts, self.config))
        except OldCookiesError as error:
            self.old_cookies_left.emit(error)
        except Exception as error:
            kind = classify_failed_login(error)
            logging.info('The login failed: %s', kind.name)
            if kind is LoginFailureKind.OTHER:
                logging.warning('%s: %s', type(error).__name__, describe_error(error))
            self.login_failed.emit(kind, error)

    def _log_in(self, session: Session) -> None:
        raise NotImplementedError

    def _save(self, session: Session, login: CheckedLogin) -> None:
        save_checked_login(session, login)
        self.login_successful.emit()


class LoginWorker(_LoginEndingWorker):
    # The user has to agree first. With the CheckedLogin, which SaveLoginWorker saves
    another_account_found = Signal(object)
    # The user has to say whether his Moodle has moved. With the CheckedLogin, the former address, and whether the
    # server there leads to the new one
    former_moodle_found = Signal(object, object, bool)
    # With the WebAnswerProblem
    answer_refused = Signal(object)

    def __init__(
        self, config: ConfigHelper, opts: MoodleDlOpts, check_login: Callable[[Session], CheckedLogin]
    ) -> None:
        "@param check_login: One of the functions of the core that try a login and save nothing"
        super().__init__(config, opts)
        self._check_login = check_login

    def _log_in(self, session: Session) -> None:
        try:
            login = self._check_login(session)
        except WebAnswerError as error:
            self.answer_refused.emit(error.problem)
            return
        former_site = find_former_moodle(session, login)
        if former_site is not None:
            self.former_moodle_found.emit(login, former_site, leads_to_login(session, former_site, login))
        elif is_of_another_account(session, login):
            self.another_account_found.emit(login)
        else:
            self._save(session, login)


class SaveLoginWorker(_LoginEndingWorker):
    "For a login that has already worked."

    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts, login: CheckedLogin) -> None:
        super().__init__(config, opts)
        self.login = login

    def _log_in(self, session: Session) -> None:
        self._save(session, self.login)


class CheckBuiltInBrowserWorker(AsyncWorker):
    # With the BrowserFault or None
    browser_checked = Signal(object)

    async def do_work(self) -> None:
        self.browser_checked.emit(await find_browser_fault())
