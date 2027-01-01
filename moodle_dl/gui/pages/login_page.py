from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QPushButton, QStackedWidget, QVBoxLayout, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.core.errors import LoginNeededError
from moodle_dl.core.login import CheckedLogin, OldCookiesError, check_password, check_token
from moodle_dl.core.login_ways import LoginWay, may_refuse_the_built_in_browser
from moodle_dl.core.moved_moodle import name_both
from moodle_dl.core.public_settings import IdentityProvider
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import FoundMoodle, SiteCheckError, SiteCheckKind, name_host
from moodle_dl.core.web_login import WebAnswerProblem, WebLogin, check_web_answer, start_web_login
from moodle_dl.failures import LoginFailureKind
from moodle_dl.gui.browser_check import BrowserFault
from moodle_dl.gui.dialogs.confirm import choose, confirm, offer_to_try_again
from moodle_dl.gui.gui_settings import last_login_way, remember_login_way
from moodle_dl.gui.login_workers import CheckBuiltInBrowserWorker, FindMoodleWorker, LoginWorker, SaveLoginWorker
from moodle_dl.gui.pages.login_address import AddressStep
from moodle_dl.gui.pages.login_in_built_in_browser import BuiltInBrowserLogin
from moodle_dl.gui.pages.login_in_normal_browser import NormalBrowserLogin
from moodle_dl.gui.pages.login_texts import explain_failed_login, explain_unexpected_failure
from moodle_dl.gui.pages.login_ways import SavedMoodleStep, WaysStep
from moodle_dl.gui.pages.login_with_token import TokenLogin
from moodle_dl.gui.widgets.moodle_card import MoodleCard
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.run_options import withdraw_saved_connection_options
from moodle_dl.types import MoodleURL
from moodle_dl.utils import PathTools

# With the kind and a technical text
_OnFailure = Callable[[LoginFailureKind, Exception], None]


class LoginPage(QWidget):
    """
    First the address, then the ways of this Moodle. Each step is a view of its own, and only this page starts
    workers and changes between the views.
    """

    login_successful = Signal()
    login_failed = Signal(str)
    switch_folder_wanted = Signal()
    back_to_files_wanted = Signal()
    # By another program or by hand
    config_change_found = Signal()

    def __init__(self, config: ConfigHelper, opts, can_switch_folder: bool = False) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self._can_switch_folder = can_switch_folder
        self._workers = WorkerSlot(self)
        # The login of this folder does not help any more, and its files are still there.
        self.is_login_again = False
        self._reason: LoginNeededError | None = None
        # The user agreed to log in as somebody else than before.
        self.has_account_changed = False
        # What the user has chosen in the second step
        self._way = LoginWay.PASSWORD
        self._provider: IdentityProvider | None = None
        self._opener: QPushButton | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._views = QStackedWidget()
        layout.addWidget(self._views)
        self.address_step = AddressStep(opts.path, can_switch_folder)
        self.address_step.check_wanted.connect(self._find_moodle)
        self.address_step.cancel_wanted.connect(self._stop_check)
        self.address_step.switch_folder_wanted.connect(self.switch_folder_wanted)
        self.address_step.back_to_files_wanted.connect(self._go_back_to_files)
        self._views.addWidget(self.address_step)
        self.built_in_browser = BuiltInBrowserLogin()
        self.built_in_browser.left.connect(self._leave_browser)
        self.built_in_browser.answer_received.connect(self._on_answer_received)
        self.built_in_browser.normal_browser_wanted.connect(self._change_to_normal_browser)
        self.built_in_browser.password_wanted.connect(self._change_to_password)
        self.built_in_browser.browser_stopped.connect(lambda: self._change_to_normal_browser(BrowserFault.STOPPED))
        self._views.addWidget(self.built_in_browser)
        # A new one for each visit
        self.saved_moodle_step: SavedMoodleStep | None = None
        self.ways_step: WaysStep | None = None
        self.token_login: TokenLogin | None = None
        self.normal_browser: NormalBrowserLogin | None = None
        self._load_config()
        self.address_step.url_input.setText(self._saved_address())

    @property
    def switch_folder_btn(self) -> QPushButton:
        return self.address_step.switch_folder_btn

    def _load_config(self) -> None:
        "The next connection is checked as the file says now."
        try:
            has_changed = Session(self.opts, self.config).load_config()
        except ConfigHelper.NoConfigError:
            if self.config.is_present():
                withdraw_saved_connection_options(self.opts)
            return
        if has_changed:
            self.config_change_found.emit()

    def _saved_address(self) -> str:
        try:
            return self.config.get_moodle_URL().url_base
        except ValueError:
            return ''

    def show_logged_out(self) -> None:
        self._begin_anew(is_login_again=False)
        self.address_step.show_logged_out()

    def log_in_again(self, reason: LoginNeededError) -> None:
        "The old login stays until the new one is saved."
        self._begin_anew(is_login_again=True)
        self._reason = reason
        self._load_config()
        address = self._saved_address()
        self.address_step.show_address(address)
        try:
            host = name_host(address)
        except SiteCheckError:
            return
        step = SavedMoodleStep(reason, host, is_encrypted=not address.startswith('http://'))
        step.back_to_files_wanted.connect(self._go_back_to_files)
        self.saved_moodle_step = step
        self._show_new_view(step)
        step.back_to_files_btn.setFocus()
        self._start_check(address, allow_http=False)

    def _begin_anew(self, is_login_again: bool) -> None:
        self.is_login_again = is_login_again
        self.has_account_changed = False
        self.address_step.show_checking(False)
        self.address_step.set_login_again(is_login_again)
        self._views.setCurrentWidget(self.address_step)
        self._forget_visit()

    def _forget_visit(self) -> None:
        "Nothing that was typed or answered stays."
        self._close_browsers()
        for view in (self.saved_moodle_step, self.ways_step, self.token_login):
            self._remove_view(view)
        self.saved_moodle_step = self.ways_step = self.token_login = None

    def _show_new_view(self, view: QWidget) -> None:
        self._views.addWidget(view)
        self._views.setCurrentWidget(view)

    def _remove_view(self, view: QWidget | None) -> None:
        if view is not None:
            self._views.removeWidget(view)
            view.deleteLater()

    def _go_back_to_files(self) -> None:
        self._stop_check()
        self._begin_anew(is_login_again=False)
        self.back_to_files_wanted.emit()

    # --- First step ---

    def _find_moodle(self, address: str, allow_http: bool) -> None:
        self.address_step.show_checking(True)
        self._start_check(address, allow_http)

    def _start_check(self, address: str, allow_http: bool) -> None:
        self._load_config()
        self._workers.start(
            FindMoodleWorker(self.config, self.opts, address, allow_http),
            {
                'moodle_found': self._show_ways,
                'check_failed': self._on_check_failed,
                'error_occurred': self._on_check_ended_unexpectedly,
            },
        )

    def _stop_check(self) -> None:
        self._workers.leave()
        self._workers.drop()

    def _on_check_failed(self, error: SiteCheckError) -> None:
        self._show_address_step()
        self.address_step.show_failure(error)
        if error.kind is not SiteCheckKind.ONLY_HTTP:
            self.login_failed.emit(error.kind.name)

    def _on_check_ended_unexpectedly(self, error: str) -> None:
        self._show_address_step()
        self.address_step.show_problem(explain_unexpected_failure(error))
        self.login_failed.emit(error)

    def _show_address_step(self) -> None:
        self.address_step.show_checking(False)
        self._views.setCurrentWidget(self.address_step)
        self._forget_visit()

    def _on_other_address(self) -> None:
        self._show_address_step()
        self.address_step.show_address(self.address_step.url_input.text())

    # --- Second step ---

    def _show_ways(self, found: FoundMoodle, news: str = '') -> None:
        self.address_step.show_checking(False)
        self._forget_visit()
        step = WaysStep(found, self._reason if self.is_login_again else None, news)
        step.other_address_wanted.connect(self._on_other_address)
        step.back_to_files_wanted.connect(self._go_back_to_files)
        step.password_entered.connect(self._on_password_entered)
        step.token_wanted.connect(self._open_token_login)
        step.provider_wanted.connect(
            lambda provider: self._start_web_login(
                LoginWay.PROVIDER, step.button_of_provider(provider.oauth_id), provider
            )
        )
        for signal, way in (
            (step.login_page_wanted, LoginWay.LOGIN_PAGE),
            (step.normal_browser_wanted, LoginWay.NORMAL_BROWSER),
        ):
            signal.connect(lambda way=way: self._start_web_login(way, step.button_of(way)))
        self.ways_step = step
        self._show_new_view(step)
        last_way = last_login_way(found.site_check.host) if self.is_login_again else (None, 0)
        step.begin(*last_way)

    def _on_password_entered(self, username: str, password: str) -> None:
        self._way, self._provider = LoginWay.PASSWORD, None
        self._show_busy(True)
        site = self.ways_step.found.site_check.site
        self._log_in(
            lambda session: check_password(session, site, username, password),
            self.ways_step.show_failed_password,
            on_cancel=self._cancel_password,
        )

    def _cancel_password(self) -> None:
        self.ways_step.clear_messages()
        self.ways_step.show_running(None)
        self.ways_step.login_btn.setFocus()

    def _show_busy(self, is_busy: bool) -> None:
        if is_busy:
            self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        else:
            self.unsetCursor()

    # --- Token ---

    def _open_token_login(self) -> None:
        site_check = self.ways_step.found.site_check
        view = TokenLogin(MoodleCard(site_check.name, site_check.host, is_encrypted=not site_check.site.use_http))
        view.left.connect(self._leave_token_login)
        view.token_entered.connect(self._on_token_entered)
        self.token_login = view
        self._show_new_view(view)
        view.begin()

    def _leave_token_login(self) -> None:
        self._views.setCurrentWidget(self.ways_step)
        self._remove_view(self.token_login)
        self.token_login = None
        self.ways_step.button_of(LoginWay.TOKEN).setFocus()

    def _on_token_entered(self, token: str, private_token: str) -> None:
        self._way, self._provider = LoginWay.TOKEN, None
        self._show_busy(True)
        site = self.ways_step.found.site_check.site
        self._log_in(
            lambda session: check_token(session, site, token, private_token or None),
            self._on_token_failed,
            on_cancel=self._cancel_token,
        )

    def _cancel_token(self) -> None:
        self.token_login.show_running(False)
        self.token_login.login_btn.setFocus()

    def _on_token_failed(self, kind: LoginFailureKind, error: Exception) -> None:
        if kind is LoginFailureKind.NOT_SAVED:
            self.token_login.show_failed_save(error)
        else:
            self.token_login.show_error(
                explain_failed_login(kind, error), is_token_wrong=kind is LoginFailureKind.REFUSED_TOKEN
            )

    # --- The end of each way ---

    def _log_in(
        self,
        check_login: Callable[[Session], CheckedLogin],
        on_failure: _OnFailure,
        on_cancel: Callable[[], None],
        on_refused_answer: Callable[[WebAnswerProblem], None] | None = None,
    ) -> None:
        "@param on_cancel: What the user has typed stays, and nothing was saved."
        self.has_account_changed = False
        self._workers.start(
            LoginWorker(self.config, self.opts, check_login),
            {
                'another_account_found': lambda login: self._ask_about_another_account(login, on_failure, on_cancel),
                'former_moodle_found': lambda login, former_site, is_led: self._ask_about_former_moodle(
                    login, former_site, is_led, on_failure, on_cancel
                ),
                'answer_refused': lambda problem: self._on_answer_refused(problem, on_refused_answer),
                **self._handlers_of_the_end(on_failure, on_cancel),
            },
        )

    def _save(self, login: CheckedLogin, on_failure: _OnFailure, on_cancel: Callable[[], None]) -> None:
        self._show_busy(True)
        self._workers.start(
            SaveLoginWorker(self.config, self.opts, login), self._handlers_of_the_end(on_failure, on_cancel)
        )

    def _handlers_of_the_end(self, on_failure: _OnFailure, on_cancel: Callable[[], None]) -> dict[str, Callable]:
        def fail(kind: LoginFailureKind, error: Exception) -> None:
            self._show_busy(False)
            on_failure(kind, error)
            self.login_failed.emit(kind.name)

        return {
            'login_successful': self._on_login_success,
            'old_cookies_left': lambda error: self._on_old_cookies_left(error, on_failure, on_cancel),
            'login_failed': fail,
            'error_occurred': lambda text: fail(LoginFailureKind.OTHER, RuntimeError(text)),
        }

    def _on_login_success(self) -> None:
        self._show_busy(False)
        host = self.ways_step.found.site_check.host
        remember_login_way(host, self._way, self._provider.oauth_id if self._provider else 0)
        if self.normal_browser is not None:
            self.normal_browser.remove_link_from_clipboard()
        self._show_address_step()
        self.login_successful.emit()
        self._begin_anew(is_login_again=False)

    def _ask_about_another_account(
        self, login: CheckedLogin, on_failure: _OnFailure, on_cancel: Callable[[], None]
    ) -> None:
        self._show_busy(False)
        wants_other_account = confirm(
            self,
            self.tr('This is another account'),
            self._explain_another_account(login.full_name),
            action=self.tr('Use this account'),
            keep=self.tr('Do not log in'),
            is_dangerous=True,
        )
        if wants_other_account:
            self.has_account_changed = True
            self._save(login, on_failure, on_cancel)
        else:
            self._show_ways(self.ways_step.found, news=self.tr('Nothing was changed.'))

    def _ask_about_former_moodle(
        self,
        login: CheckedLogin,
        former_site: MoodleURL,
        is_led: bool,
        on_failure: _OnFailure,
        on_cancel: Callable[[], None],
    ) -> None:
        self._show_busy(False)
        answer = choose(
            self,
            self.tr('Has your Moodle moved?'),
            self._explain_former_moodle(former_site, login.site, is_led),
            keep=self.tr('Do not log in'),
            actions={
                'another_moodle': self.tr('Another Moodle'),
                'has_moved': self.tr('Yes, it has moved'),
            },
        )
        if answer is None:
            self._show_ways(self.ways_step.found, news=self.tr('Nothing was changed.'))
            return
        if answer == 'has_moved':
            login = replace(login, moved_from=former_site)
        self.has_account_changed = answer == 'another_moodle'
        self._save(login, on_failure, on_cancel)

    def _explain_former_moodle(self, former_site: MoodleURL, site: MoodleURL, is_led: bool) -> str:
        where = self.tr('The files in this folder are from {}. Now you are logging in at {}.').format(
            *name_both(former_site, site)
        )
        if is_led:
            where += ' ' + self.tr('The old address already leads to the new one.')
        return '\n\n'.join(
            [
                where,
                self.tr(
                    'Has your university only given its Moodle a new address? Then Moodle-DL goes on with your files.'
                ),
                self.tr(
                    'Is it another Moodle, for example the archive of an old semester? Then better use a folder of its'
                    ' own for it, otherwise the files get mixed.'
                ),
                self.tr('Not sure? Then do not log in yet and ask the support of your university.'),
            ]
        )

    def _explain_another_account(self, name: str) -> str:
        "@param name: Empty if the Moodle does not tell it"
        sentences = [
            self.tr(
                'The folder {} belongs to another account, with its files and its choice of courses. Both would be'
                ' mixed.'
            ).format(PathTools.absolute_path(self.opts.path))
        ]
        if name:
            sentences.insert(0, self.tr('You are now {}.').format(name))
        if self._can_switch_folder:
            way_out = self.tr('For a second account, go back to your files and switch the folder in the settings.')
        else:
            way_out = self.tr('For a second account, start Moodle-DL with another folder.')
        return ' '.join([*sentences, way_out])

    def _on_old_cookies_left(
        self, error: OldCookiesError, on_failure: _OnFailure, on_cancel: Callable[[], None]
    ) -> None:
        self._show_busy(False)
        wants_to_try_again = offer_to_try_again(
            self,
            self.tr('You are not logged in yet'),
            self.tr(
                'Moodle-DL could not delete the cookies of the login before. With them, files could be loaded with the'
                ' old account, so the new login has not been saved. Maybe another program is using the files, or you'
                ' may not change anything in this folder.'
            ),
            error.details,
            keep=self.tr('Cancel'),
            action=self.tr('Try again'),
            icon='log-in',
        )
        if wants_to_try_again:
            self._save(error.login, on_failure, on_cancel)
        else:
            on_cancel()

    # --- Login on a web page ---

    def _start_web_login(self, way: LoginWay, opener: QPushButton, provider: IdentityProvider | None = None) -> None:
        self._way, self._provider, self._opener = way, provider, opener
        self.ways_step.clear_messages()
        web_login = start_web_login(self.ways_step.found.site_check, provider)
        is_google = provider is not None and may_refuse_the_built_in_browser(provider.name)
        if way is LoginWay.NORMAL_BROWSER or is_google:
            self._open_normal_browser(web_login, is_google=is_google)
            return
        self._show_busy(True)
        self.ways_step.show_running(opener, self.tr('Opening...'))
        self._workers.start(
            CheckBuiltInBrowserWorker(),
            {
                'browser_checked': lambda fault: self._on_built_in_browser_checked(web_login, fault),
                'error_occurred': lambda _: self._on_built_in_browser_checked(web_login, BrowserFault.DOES_NOT_START),
            },
        )

    def _on_built_in_browser_checked(self, web_login: WebLogin, fault: BrowserFault | None) -> None:
        self._show_busy(False)
        self.ways_step.show_running(None)
        if fault is None:
            self._views.setCurrentWidget(self.built_in_browser)
            self.built_in_browser.open(web_login, self.opts.skip_cert_verify)
        else:
            self._open_normal_browser(web_login, fault)

    def _on_answer_received(self, answer: str) -> None:
        self._check_answer(self.built_in_browser.web_view.web_login, answer, self._on_browser_login_failed)

    def _on_link_entered(self, link: str) -> None:
        self._check_answer(self.normal_browser.web_login, link, self.normal_browser.show_failed_login)

    def _check_answer(self, web_login: WebLogin, answer: str, on_failure: _OnFailure) -> None:
        self._log_in(
            lambda session: check_web_answer(session, web_login, answer),
            on_failure,
            on_cancel=self._leave_browser,
            on_refused_answer=self._on_browser_answer_refused
            if self.normal_browser is None
            else self.normal_browser.show_refused_link,
        )

    def _on_answer_refused(self, problem: WebAnswerProblem, show: Callable[[WebAnswerProblem], None]) -> None:
        self._show_busy(False)
        show(problem)

    def _on_browser_answer_refused(self, problem: WebAnswerProblem) -> None:
        if problem is WebAnswerProblem.OTHER_LOGIN:
            text = self.tr('The answer belongs to another login. Open the login page again.')
        else:
            text = self.tr('The answer of the Moodle is not complete. Open the login page again.')
        self._leave_browser()
        self.ways_step.show_problem(self._opener, explain_unexpected_failure(text))
        self.login_failed.emit(problem.name)

    def _on_browser_login_failed(self, kind: LoginFailureKind, error: Exception) -> None:
        self._leave_browser()
        self.ways_step.show_failure(self._opener, kind, error)

    def _change_to_normal_browser(self, fault: BrowserFault | None = None) -> None:
        self._open_normal_browser(self.built_in_browser.web_view.web_login.start_again(), fault)

    def _change_to_password(self) -> None:
        self._leave_browser()
        self.ways_step.show_password()

    def _open_normal_browser(
        self, web_login: WebLogin, fault: BrowserFault | None = None, is_google: bool = False
    ) -> None:
        self._close_browsers()
        view = NormalBrowserLogin(web_login, fault, is_google)
        view.left.connect(self._leave_browser)
        view.link_entered.connect(self._on_link_entered)
        view.password_wanted.connect(self._change_to_password)
        self.normal_browser = view
        self._show_new_view(view)
        view.begin()

    def _leave_browser(self) -> None:
        self._views.setCurrentWidget(self.ways_step)
        self._close_browsers()
        self._opener.setFocus()

    def cleanup(self) -> None:
        """Public cleanup method. Call before the application exits."""
        # Otherwise the program waits for a check of the built-in browser that hangs.
        self._workers.leave()
        self._workers.cancel()
        self._close_browsers()

    def _close_browsers(self) -> None:
        self.built_in_browser.close_browser()
        if self.normal_browser is not None:
            self.normal_browser.web_login.end()
            self._remove_view(self.normal_browser)
            self.normal_browser = None
