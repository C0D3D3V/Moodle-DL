from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.config import ConfigHelper
from moodle_dl.core.login import OldCookiesError
from moodle_dl.core.site_check import SiteCheckError, SiteCheckKind, parse_address
from moodle_dl.core.web_login import WebAnswerProblem, WebLogin
from moodle_dl.gui.browser_check import BrowserFault
from moodle_dl.gui.dialogs.confirm import offer_to_try_again
from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.pages.login_in_built_in_browser import BuiltInBrowserLogin
from moodle_dl.gui.pages.login_in_normal_browser import NormalBrowserLogin
from moodle_dl.gui.theme import (
    ICON_IN_A_CARD,
    SPACE,
    SPACE_BESIDE_A_PAGE,
    SPACE_BESIDE_THE_LOGIN,
    SPACE_LARGE,
    icon_size,
)
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import ChoiceCard, ChoiceGroup, button, field, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import PageScroll
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import (
    LoginWorker,
    SaveLoginWorker,
    SSOTokenWorker,
    StartWebLoginWorker,
    TokenLoginWorker,
    explain_missing_encryption,
)

_LETTERS_WITH_WELCOME = 90
_LETTERS_WITH_MUCH_ROOM = 125


class LoginPage(QWidget):
    login_successful = Signal()
    login_failed = Signal(str)

    def __init__(self, config: ConfigHelper, opts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self._workers = WorkerSlot(self)
        self.normal_browser: NormalBrowserLogin | None = None
        # While the page asks about the address
        self._log_in_again: Callable[[], None] | None = None
        self._real_address = ''
        self._address_with_accepted_http = ''

        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._views = QStackedWidget()
        self._views.addWidget(self._build_form_view())
        self.built_in_browser = BuiltInBrowserLogin()
        self.built_in_browser.left.connect(self._leave_browser)
        self.built_in_browser.answer_received.connect(self._on_answer_received)
        self.built_in_browser.normal_browser_wanted.connect(self._change_to_normal_browser)
        self.built_in_browser.password_wanted.connect(self._change_to_password)
        self.built_in_browser.browser_stopped.connect(lambda: self._change_to_normal_browser(BrowserFault.STOPPED))
        self._views.addWidget(self.built_in_browser)
        layout.addWidget(self._views)
        self._choose_method('normal')
        self._prefill_url()

    def _build_form_view(self) -> QWidget:
        view = QWidget()
        columns = QHBoxLayout(view)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(0)
        self._welcome = self._build_welcome()
        columns.addWidget(self._welcome, 1)

        self._form = PageScroll()
        form = self._form.content
        form.addStretch()
        form.addWidget(text_label(self.tr('Log in to Moodle'), 'headline'))
        self.logged_out_message = Message()
        form.addWidget(self.logged_out_message)

        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText('https://moodle.example.com')
        self.url_input.returnPressed.connect(self._on_return_pressed)
        form.addLayout(
            field(
                'moodle_address',
                self.tr('Address of your Moodle'),
                self.url_input,
                self.tr('Copy it from your browser.'),
            )
        )
        self.address_status = Message()
        form.addWidget(self.address_status)
        self._answers = self._build_answers()
        form.addWidget(self._answers)

        question = self.tr('How do you log in to Moodle?')
        form.addWidget(text_label(question, 'label'))
        self._method_buttons = ChoiceGroup(self)
        self.login_methods: dict[str, ChoiceCard] = {}
        for method, icon, name, explanation in (
            (
                'normal',
                'user',
                self.tr('User name and password'),
                self.tr('If you type them directly into Moodle.'),
            ),
            (
                'sso',
                'landmark',
                self.tr('Login page of my university'),
                self.tr('If your browser leads you to a page of your university when you log in (SSO).'),
            ),
            ('token', 'key-round', self.tr('Token'), self.tr('For experts who already have a Moodle token.')),
        ):
            card = ChoiceCard(icon, name, explanation, question)
            card.radio.setObjectName(f'login_method_{method}')
            card.radio.toggled.connect(lambda checked, method=method: checked and self._show_fields_of(method))
            self._method_buttons.addButton(card.radio)
            self.login_methods[method] = card
            form.addWidget(card)

        self._fields = {
            'sso': self._build_sso_fields(),
            'normal': self._build_password_fields(),
            'token': self._build_token_fields(),
        }
        for fields in self._fields.values():
            form.addWidget(fields)
        form.addStretch()
        columns.addWidget(self._form, 2)
        return view

    def _build_answers(self) -> FlowRow:
        "Below a question about the address"
        self.accept_http_btn = button(
            'continue_without_encryption', self.tr('Continue without encryption'), kind='danger'
        )
        self.accept_http_btn.clicked.connect(self._on_http_accepted)
        self.use_address_btn = button('use_this_address', self.tr('Use this address'))
        self.use_address_btn.clicked.connect(self._on_real_address_accepted)
        answers = FlowRow()
        answers.add(self.accept_http_btn)
        answers.add(self.use_address_btn)
        answers.hide()
        self.url_input.textChanged.connect(self._forget_question)
        return answers

    def _build_welcome(self) -> QFrame:
        welcome = QFrame()
        welcome.setObjectName('welcome')
        layout = QVBoxLayout(welcome)
        layout.setContentsMargins(SPACE_BESIDE_A_PAGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE_LARGE)
        layout.addStretch()
        layout.addWidget(text_label(self.tr('Your course files,\non your computer'), 'welcome title'))
        layout.addSpacing(SPACE)
        for icon, step, explanation in (
            ('log-in', self.tr('Log in once'), self.tr('Your password is not saved.')),
            ('list-checks', self.tr('Choose your courses'), self.tr('And what to download from them.')),
            ('download', self.tr('Download'), self.tr('Later only what is new or changed.')),
        ):
            row = QHBoxLayout()
            row.setSpacing(SPACE)
            icon_label = QLabel()
            set_label_icon(icon_label, icon, 'on_welcome', icon_size(ICON_IN_A_CARD))
            row.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignTop)
            texts = QVBoxLayout()
            texts.setSpacing(0)
            texts.addWidget(text_label(step, 'heading'))
            texts.addWidget(text_label(explanation))
            row.addLayout(texts, 1)
            layout.addLayout(row)
        layout.addStretch()
        return welcome

    def _build_password_fields(self) -> QWidget:
        fields, layout = self._new_fields()
        self.username_input = QLineEdit()
        self.username_input.returnPressed.connect(self._on_login_clicked)
        layout.addLayout(field('username', self.tr('User name'), self.username_input))
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.returnPressed.connect(self._on_login_clicked)
        layout.addLayout(field('password', self.tr('Password'), self.password_input))
        self.login_btn = button('log_in', self.tr('Log in'), 'log-in', 'primary', is_large=True)
        self.login_btn.clicked.connect(self._on_login_clicked)
        layout.addWidget(self.login_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.normal_status = Message()
        layout.addWidget(self.normal_status)
        return fields

    def _build_sso_fields(self) -> QWidget:
        fields, layout = self._new_fields()
        self.sso_open_btn = button(
            'open_login_page', self.tr('Open the login page'), 'log-in', 'primary', is_large=True
        )
        self.sso_open_btn.clicked.connect(self._on_sso_open_clicked)
        self.normal_browser_btn = button(
            'open_normal_browser', self.tr('Log in with my normal browser'), 'globe', is_large=True
        )
        self.normal_browser_btn.clicked.connect(self._on_normal_browser_clicked)
        ways = FlowRow()
        ways.add(self.sso_open_btn)
        ways.add(self.normal_browser_btn)
        layout.addWidget(ways)
        self.sso_status = Message()
        layout.addWidget(self.sso_status)
        return fields

    def _build_token_fields(self) -> QWidget:
        fields, layout = self._new_fields()
        self.token_input = QLineEdit()
        self.token_input.setPlaceholderText(self.tr('Paste your Moodle token here'))
        self.token_input.returnPressed.connect(self._on_token_login_clicked)
        layout.addLayout(field('token', self.tr('Token'), self.token_input))
        self.private_token_input = QLineEdit()
        self.private_token_input.setPlaceholderText(self.tr('Optional'))
        self.private_token_input.returnPressed.connect(self._on_token_login_clicked)
        layout.addLayout(field('private_token', self.tr('Private token'), self.private_token_input))
        self.token_login_btn = button('save_token', self.tr('Save token'), 'key-round', 'primary', is_large=True)
        self.token_login_btn.clicked.connect(self._on_token_login_clicked)
        layout.addWidget(self.token_login_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.token_status = Message()
        layout.addWidget(self.token_status)
        return fields

    @staticmethod
    def _new_fields() -> tuple[QWidget, QVBoxLayout]:
        fields = QWidget()
        layout = QVBoxLayout(fields)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE)
        return fields, layout

    def _choose_method(self, method: str) -> None:
        self.login_methods[method].radio.setChecked(True)

    def _show_fields_of(self, method: str) -> None:
        self._forget_question()
        for name, card in self.login_methods.items():
            card.set_chosen(name == method)
        for name, fields in self._fields.items():
            fields.setVisible(name == method)

    def _on_return_pressed(self) -> None:
        if self.login_methods['sso'].radio.isChecked():
            self._on_sso_open_clicked()
        elif self.login_methods['normal'].radio.isChecked():
            self._on_login_clicked()
        else:
            self._on_token_login_clicked()

    def show_logged_out(self) -> None:
        self.password_input.clear()
        self.token_input.clear()
        self.private_token_input.clear()
        self._address_with_accepted_http = ''
        for message in (self.address_status, self.normal_status, self.sso_status, self.token_status):
            message.clear()
        self.logged_out_message.show_text(self.tr('You are logged out.'))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # The form needs the width more than the welcome does, also with a large font.
        letters = self.width() // self.fontMetrics().averageCharWidth()
        self._welcome.setVisible(letters > _LETTERS_WITH_WELCOME)
        beside = SPACE_BESIDE_THE_LOGIN if letters > _LETTERS_WITH_MUCH_ROOM else SPACE_BESIDE_A_PAGE
        self._form.content.setContentsMargins(beside, SPACE_LARGE, beside, SPACE_LARGE)

    def _prefill_url(self) -> None:
        """Pre-fill Moodle URL fields from existing config."""
        try:
            self.config.load()
            moodle_url = self.config.get_moodle_URL()
            url_str = moodle_url.url_base
            self.url_input.setText(url_str)
        except (ConfigHelper.NoConfigError, ValueError):
            pass

    def _read_address(self) -> str:
        "The address of the first field. Empty if it can not be used, and the page says why."
        address = self.url_input.text().strip()
        text = self.tr('Enter the address of your Moodle.')
        if address:
            try:
                parse_address(address)
                self._forget_question()
                self.address_status.clear()
                return address
            except SiteCheckError:
                text = self.tr('This is not an address of a Moodle. Copy it from your browser.')
        self._show_error(self.address_status, text, self.url_input)
        return ''

    # --- Decisions about the address ---

    def _is_http_accepted(self) -> bool:
        return self._address_with_accepted_http == self.url_input.text()

    def _ask_about_the_address(self, question: SiteCheckError, log_in_again: Callable[[], None]) -> None:
        "Only the button below the question goes on. It does once more what the user has pressed."
        if question.kind is SiteCheckKind.ONLY_HTTP:
            text = self.tr(
                'This Moodle does not encrypt the connection. Others in the same network could read your password.'
                ' Nothing has been sent yet.'
            )
        else:
            text = self.tr(
                'This Moodle has another address than the one you entered: {}. Go on only if you know it. Nothing has'
                ' been sent yet.'
            ).format(question.host)
        self._real_address = question.address
        self._log_in_again = log_in_again
        self.accept_http_btn.setVisible(question.kind is SiteCheckKind.ONLY_HTTP)
        self.use_address_btn.setVisible(question.kind is SiteCheckKind.OTHER_ADDRESS)
        self.address_status.show_text(text, 'warning')
        self.url_input.setFocus()
        self._answers.show()
        self._form.follow(self.url_input, until=self._answers)

    def _forget_question(self) -> None:
        if self._log_in_again is not None:
            self._log_in_again = None
            self._answers.hide()
            self.address_status.clear()

    def _on_http_accepted(self) -> None:
        self._address_with_accepted_http = self.url_input.text()
        self._go_on_with_the_login()

    def _on_real_address_accepted(self) -> None:
        log_in_again = self._log_in_again
        self.url_input.setText(self._real_address)
        self._log_in_again = log_in_again
        self._go_on_with_the_login()

    def _go_on_with_the_login(self) -> None:
        log_in_again = self._log_in_again
        self.url_input.setFocus()
        self._forget_question()
        log_in_again()

    # --- Cookies of another account ---

    def _on_old_cookies_left(
        self,
        error: OldCookiesError,
        on_success: Callable[[], None],
        on_failure: Callable[[str], None],
        on_cancel: Callable[[], None],
    ) -> None:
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
        if not wants_to_try_again:
            on_cancel()
            return
        self._workers.start(
            SaveLoginWorker(self.config, self.opts, error.login),
            {
                'login_successful': on_success,
                'old_cookies_left': lambda error: self._on_old_cookies_left(error, on_success, on_failure, on_cancel),
                'login_failed': on_failure,
                'error_occurred': on_failure,
            },
        )

    def _show_error(self, message: Message, text: str, field_to_correct: QWidget) -> None:
        message.show_text(text, 'error')
        field_to_correct.setFocus()
        self._form.follow(field_to_correct, until=message)

    # --- Normal Login ---

    def _on_login_clicked(self) -> None:
        """Handle normal login button click."""
        # Enter in a field does not look at the disabled button.
        if not self.login_btn.isEnabled():
            return
        address = self._read_address()
        if not address:
            return

        username = self.username_input.text().strip()
        password = self.password_input.text()

        if not username or not password:
            empty_field = self.password_input if username else self.username_input
            self._show_error(self.normal_status, self.tr('Enter your user name and your password.'), empty_field)
            return

        self._show_running_login(True)
        self.normal_status.show_text(self.tr('Logging in...'), 'info')

        self._workers.start(
            LoginWorker(self.config, self.opts, address, self._is_http_accepted(), username, password),
            {
                'login_successful': self._on_worker_login_success,
                'decision_needed': self._on_decision_needed,
                'old_cookies_left': lambda error: self._on_old_cookies_left(
                    error, self._on_worker_login_success, self._on_worker_login_failed, self._cancel_login
                ),
                'login_rejected': self._on_login_rejected,
                'connection_failed': self._on_connection_failed,
                'apps_refused': self._on_apps_refused,
                'moodle_has_problem': self._on_moodle_has_problem,
                'encryption_missing': self._on_encryption_missing,
                'login_failed': self._on_worker_login_failed,
                'error_occurred': self._on_worker_login_failed,
            },
        )

    def _show_running_login(self, is_running: bool) -> None:
        "Two logins at the same time would replace each other's token, so the other ways wait."
        self.url_input.setReadOnly(is_running)
        self.login_btn.setEnabled(not is_running)
        self.login_btn.setText(self.tr('Logging in...') if is_running else self.tr('Log in'))
        for card in self.login_methods.values():
            card.setEnabled(not is_running)
        if is_running:
            self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        else:
            self.unsetCursor()

    def _on_worker_login_success(self) -> None:
        """Handle successful normal login."""
        self._show_running_login(False)
        self.normal_status.clear()
        self.password_input.clear()
        self._address_with_accepted_http = ''
        self.login_successful.emit()

    def _on_decision_needed(self, question: SiteCheckError) -> None:
        self._show_running_login(False)
        self.normal_status.clear()
        self._ask_about_the_address(question, self._on_login_clicked)

    def _cancel_login(self) -> None:
        self._show_running_login(False)
        self.normal_status.clear()
        self.login_btn.setFocus()

    def _on_login_rejected(self) -> None:
        self._end_failed_login(
            self.tr(
                'Moodle does not know this combination of user name and password. If you normally see a page of your'
                ' university, choose that way above.'
            ),
            self.password_input,
        )

    def _on_connection_failed(self, error_msg: str) -> None:
        self._end_failed_login(self._text_of_failed_connection(error_msg), self.url_input)

    def _on_apps_refused(self, error_msg: str) -> None:
        self._end_failed_login(self._text_of_refused_apps(error_msg), self.url_input)

    def _on_moodle_has_problem(self, error_msg: str) -> None:
        self._end_failed_login(self._text_of_problem_of_moodle(error_msg), self.login_btn)

    def _on_encryption_missing(self) -> None:
        self._end_failed_login(explain_missing_encryption(), self.url_input)

    def _on_worker_login_failed(self, error_msg: str) -> None:
        self._end_failed_login(self.tr('The login did not work: {}').format(error_msg), self.password_input)

    def _text_of_failed_connection(self, error_msg: str) -> str:
        return (
            self.tr('Moodle can not be reached. Check the address and your internet connection.\n{}')
            .format(error_msg)
            .rstrip()
        )

    def _text_of_refused_apps(self, error_msg: str) -> str:
        return (
            self.tr('This address does not answer like a Moodle that allows apps. Check the address.\n{}')
            .format(error_msg)
            .rstrip()
        )

    def _text_of_problem_of_moodle(self, error_msg: str) -> str:
        return self.tr('Moodle has a problem at the moment. Try again later.\n{}').format(error_msg).rstrip()

    def _end_failed_login(self, text: str, field_to_correct: QWidget) -> None:
        self._show_running_login(False)
        self._show_error(self.normal_status, text, field_to_correct)
        self.login_failed.emit(text)

    # --- Token Login ---

    def _on_token_login_clicked(self) -> None:
        """Handle token-based login."""
        # Enter in a field does not look at the disabled button.
        if not self.token_login_btn.isEnabled():
            return
        address = self._read_address()
        if not address:
            return

        token = self.token_input.text().strip()
        if not token:
            self._show_error(self.token_status, self.tr('Enter a token.'), self.token_input)
            return

        private_token = self.private_token_input.text().strip() or None

        self._show_saving_token(True)
        self.token_status.clear()
        self._workers.start(
            TokenLoginWorker(self.config, self.opts, address, self._is_http_accepted(), token, private_token),
            {
                'login_successful': self._on_token_saved,
                'decision_needed': self._on_decision_needed_for_the_token,
                'old_cookies_left': lambda error: self._on_old_cookies_left(
                    error, self._on_token_saved, self._on_token_not_saved, self._cancel_token
                ),
                'connection_failed': lambda error: self._end_failed_token(self._text_of_failed_connection(error)),
                'apps_refused': lambda error: self._end_failed_token(self._text_of_refused_apps(error)),
                'moodle_has_problem': lambda error: self._end_failed_token(self._text_of_problem_of_moodle(error)),
                'encryption_missing': lambda: self._end_failed_token(explain_missing_encryption()),
                'login_failed': self._on_token_not_saved,
                'error_occurred': self._on_token_not_saved,
            },
        )

    def _show_saving_token(self, is_saving: bool) -> None:
        self.url_input.setReadOnly(is_saving)
        self.token_login_btn.setEnabled(not is_saving)
        self.token_login_btn.setText(self.tr('Saving...') if is_saving else self.tr('Save token'))
        for card in self.login_methods.values():
            card.setEnabled(not is_saving)
        if is_saving:
            self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        else:
            self.unsetCursor()

    def _on_token_saved(self) -> None:
        self._show_saving_token(False)
        self._address_with_accepted_http = ''
        self.login_successful.emit()

    def _on_decision_needed_for_the_token(self, question: SiteCheckError) -> None:
        self._show_saving_token(False)
        self._ask_about_the_address(question, self._on_token_login_clicked)

    def _cancel_token(self) -> None:
        self._show_saving_token(False)
        self.token_login_btn.setFocus()

    def _on_token_not_saved(self, error_msg: str) -> None:
        self._end_failed_token(self.tr('The token could not be saved: {}').format(error_msg), self.token_input)

    def _end_failed_token(self, text: str, field_to_correct: QWidget | None = None) -> None:
        self._show_saving_token(False)
        self._show_error(self.token_status, text, field_to_correct or self.url_input)

    # --- Login on a web page ---

    def _on_sso_open_clicked(self) -> None:
        self._start_web_login(wants_built_in_browser=True)

    def _on_normal_browser_clicked(self) -> None:
        self._start_web_login(wants_built_in_browser=False)

    def _start_web_login(self, wants_built_in_browser: bool) -> None:
        # Enter in a field does not look at the disabled button.
        if not self.sso_open_btn.isEnabled():
            return
        address = self._read_address()
        if not address:
            return

        self.sso_status.clear()
        self._show_opening_browser(self.sso_open_btn if wants_built_in_browser else self.normal_browser_btn)
        self._workers.start(
            StartWebLoginWorker(self.config, self.opts, address, self._is_http_accepted(), wants_built_in_browser),
            {
                'decision_needed': lambda question: self._on_decision_needed_for_the_browser(
                    question, wants_built_in_browser
                ),
                'web_login_started': lambda web_login, fault: self._show_web_login(
                    web_login, wants_built_in_browser, fault
                ),
                'connection_failed': lambda error: self._end_failed_opening(self._text_of_failed_connection(error)),
                'apps_refused': lambda error: self._end_failed_opening(self._text_of_refused_apps(error)),
                'moodle_has_problem': lambda error: self._end_failed_opening(self._text_of_problem_of_moodle(error)),
                'encryption_missing': lambda: self._end_failed_opening(explain_missing_encryption()),
                'login_failed': self._on_opening_failed,
                'error_occurred': self._on_opening_failed,
            },
        )

    def _on_decision_needed_for_the_browser(self, question: SiteCheckError, wants_built_in_browser: bool) -> None:
        self._show_opening_browser(None)
        self._ask_about_the_address(question, lambda: self._start_web_login(wants_built_in_browser))

    def _show_opening_browser(self, pressed: QPushButton | None) -> None:
        "The other ways wait, because only one worker runs at a time. `pressed` is None at the end."
        self.url_input.setReadOnly(pressed is not None)
        self.sso_open_btn.setText(self.tr('Open the login page'))
        self.normal_browser_btn.setText(self.tr('Log in with my normal browser'))
        if pressed is not None:
            pressed.setText(self.tr('Opening...'))
        for control in (self.sso_open_btn, self.normal_browser_btn, *self.login_methods.values()):
            control.setEnabled(pressed is None)
        if pressed is not None:
            self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        else:
            self.unsetCursor()

    def _on_opening_failed(self, error_msg: str) -> None:
        self._end_failed_opening(self.tr('The login did not work: {}').format(error_msg))

    def _end_failed_opening(self, text: str) -> None:
        self._show_opening_browser(None)
        self._show_error(self.sso_status, text, self.url_input)
        self.login_failed.emit(text)

    def _show_web_login(self, web_login: WebLogin, wants_built_in_browser: bool, fault: BrowserFault | None) -> None:
        self._show_opening_browser(None)
        if wants_built_in_browser and fault is None:
            self._views.setCurrentWidget(self.built_in_browser)
            self.built_in_browser.open(web_login, self.opts.skip_cert_verify)
        else:
            self._open_normal_browser(web_login, fault)

    def _on_answer_received(self, answer: str) -> None:
        self._save_answer(
            self.built_in_browser.web_view.web_login,
            answer,
            on_refused=self._on_answer_refused,
            on_failed=self._on_sso_login_failed,
        )

    def _save_answer(self, web_login: WebLogin, answer: str, on_refused: Callable, on_failed: Callable) -> None:
        self._workers.start(
            SSOTokenWorker(self.config, self.opts, web_login, answer),
            {
                'login_successful': self._on_sso_login_success,
                'answer_refused': on_refused,
                'old_cookies_left': lambda error: self._on_old_cookies_left(
                    error, self._on_sso_login_success, on_failed, self._leave_browser
                ),
                'login_failed': on_failed,
                'error_occurred': on_failed,
            },
        )

    def _on_sso_login_success(self) -> None:
        if self.normal_browser is not None:
            self.normal_browser.remove_link_from_clipboard()
        self._leave_browser()
        self._address_with_accepted_http = ''
        self.login_successful.emit()

    def _on_answer_refused(self, problem: WebAnswerProblem) -> None:
        if problem is WebAnswerProblem.OTHER_LOGIN:
            text = self.tr('The answer belongs to another login. Open the login page again.')
        else:
            text = self.tr('The answer of the Moodle is not complete. Open the login page again.')
        self._on_sso_login_failed(text)

    def _on_sso_login_failed(self, error_msg: str) -> None:
        self._leave_browser()
        self.sso_status.show_text(self.tr('The login did not work: {}').format(error_msg), 'error')
        self.login_failed.emit(error_msg)

    def _change_to_normal_browser(self, fault: BrowserFault | None = None) -> None:
        self._open_normal_browser(self.built_in_browser.web_view.web_login.start_again(), fault)

    def _change_to_password(self) -> None:
        self._leave_browser()
        self._choose_method('normal')
        self.username_input.setFocus()

    def _open_normal_browser(self, web_login: WebLogin, fault: BrowserFault | None = None) -> None:
        self._close_browsers()
        view = NormalBrowserLogin(web_login, fault)
        view.left.connect(self._leave_browser)
        view.link_entered.connect(self._on_link_entered)
        view.password_wanted.connect(self._change_to_password)
        self.normal_browser = view
        self._views.addWidget(view)
        self._views.setCurrentWidget(view)
        view.begin()

    def _on_link_entered(self, link: str) -> None:
        self._save_answer(
            self.normal_browser.web_login,
            link,
            on_refused=self.normal_browser.show_refused_link,
            on_failed=lambda error: self.normal_browser.show_failure(
                self.tr('The login did not work: {}').format(error)
            ),
        )

    def _leave_browser(self) -> None:
        opener = self.sso_open_btn if self.normal_browser is None else self.normal_browser_btn
        self._views.setCurrentIndex(0)
        self._close_browsers()
        opener.setFocus()

    def cleanup(self) -> None:
        """Public cleanup method. Call before the application exits."""
        # Otherwise the program waits for a check of the built-in browser that hangs.
        self._workers.cancel()
        self._close_browsers()

    def _close_browsers(self) -> None:
        self.built_in_browser.close_browser()
        if self.normal_browser is not None:
            self.normal_browser.web_login.end()
            self._views.removeWidget(self.normal_browser)
            self.normal_browser.deleteLater()
            self.normal_browser = None
