"The second step of a login: the ways that this Moodle offers."

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QLineEdit, QPushButton, QVBoxLayout, QWidget

from moodle_dl.core.errors import LoggedOutError, LoginNeededError, RefusedRedirectError
from moodle_dl.core.login_ways import LoginWay, LoginWays, find_login_ways
from moodle_dl.core.site_check import FoundMoodle, SiteCheck
from moodle_dl.failures import LoginFailureKind, MovedMoodleError
from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.open_link import open_link
from moodle_dl.gui.pages.login_texts import explain_failed_login, explain_other_address
from moodle_dl.gui.theme import SPACE
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import (
    GAP_BELOW_A_LABEL,
    ElidedButton,
    button,
    field,
    set_button_look,
    text_label,
)
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.moodle_card import MoodleCard
from moodle_dl.gui.widgets.welcome_frame import WelcomeFrame


class _LoginFrame(WelcomeFrame):
    """
    The headline, and below the content the way back to the files if somebody logs in again. Add a widget to the
    page before you show it. Without a parent it opens as a window of its own.
    """

    back_to_files_wanted = Signal()

    def __init__(self, reason: LoginNeededError | None, is_address_below: bool = False) -> None:
        """
        @param reason: Of a login again
        @param is_address_below: The page itself says where the Moodle is now.
        """
        super().__init__()
        self._is_login_again = is_login_again = reason is not None
        form = self.form.content
        form.addStretch()
        headline = self.tr('Log in again') if is_login_again else self.tr('Log in to Moodle')
        form.addWidget(text_label(headline, 'headline'))
        if is_login_again:
            why = Message()
            form.addWidget(why)
            if is_address_below:
                text = self.tr('Your files and settings stay.')
            elif isinstance(reason, RefusedRedirectError):
                text = f'{explain_other_address(reason)} ' + self.tr('Your files and settings stay.')
            elif isinstance(reason, LoggedOutError):
                text = self.tr('Moodle-DL was logged out somewhere else. Your files and settings stay.')
            else:
                text = self.tr('Your login has expired. That is normal after some weeks. Your files and settings stay.')
            why.show_text(text, 'info')
        self.back_to_files_btn: QPushButton | None = None

    def _add_end(self) -> None:
        if self._is_login_again:
            self.back_to_files_btn = button('back_to_files', self.tr('Back to my files'), 'arrow-left')
            self.back_to_files_btn.clicked.connect(self.back_to_files_wanted)
            self.form.content.addWidget(self.back_to_files_btn, 0, Qt.AlignmentFlag.AlignLeft)
            escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
            escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            escape.activated.connect(self.back_to_files_btn.click)
        self.form.content.addStretch()


class SavedMoodleStep(_LoginFrame):
    "While the Moodle of the saved login is asked for its ways."

    def __init__(self, reason: LoginNeededError, host: str, is_encrypted: bool) -> None:
        super().__init__(reason)
        self.form.content.addWidget(MoodleCard(host, host, is_encrypted))
        self.message = Message()
        self.form.content.addWidget(self.message)
        self.message.show_text(self.tr('Looking for your Moodle...'), 'info')
        self._add_end()


class WaysStep(_LoginFrame):
    "For one visit, so no password stays in its fields."

    other_address_wanted = Signal()
    # With the IdentityProvider
    provider_wanted = Signal(object)
    login_page_wanted = Signal()
    normal_browser_wanted = Signal()
    # The user name and the password
    password_entered = Signal(str, str)
    token_wanted = Signal()

    def __init__(self, found: FoundMoodle, reason: LoginNeededError | None = None, news: str = '') -> None:
        """
        @param reason: Of a login again
        @param news: What has just happened, shown above everything else
        """
        # A login at an address without encryption needs the longer warning.
        self._new_address_text = ''
        if isinstance(reason, MovedMoodleError) and not found.site_check.site.use_http:
            if found.is_at_another_address and reason.host == found.site_check.host:
                self._new_address_text = explain_other_address(reason)
        super().__init__(reason, is_address_below=self._new_address_text != '')
        self.found = found
        self._ways: LoginWays = find_login_ways(found.site_check)
        # In the order of the page
        self.way_buttons: list[QPushButton] = []
        self._button_of: dict[LoginWay, QPushButton] = {}
        self._message_of: dict[QPushButton, Message] = {}
        # Is filled as long as the fields of the password are hidden. With its icon
        self._main_way: tuple[QPushButton, str] | None = None
        self._is_running = False
        self.news = Message()
        self.form.content.addWidget(self.news)
        if news:
            self.news.show_text(news, 'info')
        self._add_card()
        for way in self._ways.usual:
            if way is LoginWay.PROVIDER:
                self._add_providers()
            elif way is LoginWay.LOGIN_PAGE:
                self._add_login_page()
            elif way is LoginWay.PASSWORD:
                self.password_fields = self._build_password_fields(self._ways.usual[0] is not LoginWay.PASSWORD)
                self.form.content.addWidget(self.password_fields)
        self._add_other_ways()
        self._add_end()
        self._fit_main_button()
        self._show_others(not self._site_check.are_ways_known, is_announced=False)

    @property
    def _site_check(self) -> SiteCheck:
        return self.found.site_check

    # --- Parts ---

    def _add_card(self) -> None:
        site_check = self._site_check
        self.card = MoodleCard(site_check.name, site_check.host, is_encrypted=not site_check.site.use_http)
        self.other_address_btn = button('other_address', self.tr('Other address'), kind='flat')
        self.other_address_btn.clicked.connect(self.other_address_wanted)
        self.card.add_button(self.other_address_btn)
        self.form.content.addWidget(self.card)
        self.address_warning = Message()
        self.form.content.addWidget(self.address_warning)
        if self.found.is_at_another_address:
            self.address_warning.show_text(self._warn_of_other_address(), 'warning', is_announced=False)
        if not site_check.are_ways_known:
            unknown_ways = Message()
            self.form.content.addWidget(unknown_ways)
            unknown_ways.show_text(
                self.tr('This Moodle does not say how you can log in. Try what you do in the browser.'), 'info'
            )

    def _warn_of_other_address(self) -> str:
        if self._new_address_text:
            return f'{self._new_address_text} ' + self.tr('Go on only if you know this address.')
        if self._site_check.site.use_http:
            text = self.tr(
                'This Moodle has another address than the one you entered: {}. The connection there is not encrypted.'
                ' Go on only if you know this address.'
            )
        else:
            text = self.tr('This Moodle has another address than the one you entered: {}. Go on only if you know it.')
        return text.format(self._site_check.host)

    def _add_providers(self) -> None:
        providers = self._site_check.providers
        block = self._new_block()
        block.addWidget(text_label(self.tr('What do you click in the browser when you log in?'), 'label'))
        is_alone = len(providers) == 1 and LoginWay.PASSWORD not in self._ways.usual
        message = Message()
        for provider in providers:
            provider_btn = ElidedButton(
                f'provider_{provider.oauth_id}',
                provider.name,
                'landmark',
                'primary' if is_alone else '',
                is_large=is_alone,
            )
            provider_btn.setAccessibleName(self.tr('Log in with {}').format(provider.name))
            provider_btn.clicked.connect(lambda _=False, provider=provider: self.provider_wanted.emit(provider))
            if is_alone:
                self._main_way = provider_btn, 'landmark'
            block.addWidget(provider_btn, 0, Qt.AlignmentFlag.AlignLeft)
            self.way_buttons.append(provider_btn)
            self._message_of[provider_btn] = message
        block.addWidget(message)

    def button_of_provider(self, provider_id: int) -> QPushButton | None:
        return self.findChild(QPushButton, f'provider_{provider_id}')

    def _add_login_page(self) -> None:
        text = self.tr('You log in on the page of your university. Then Moodle-DL continues by itself.')
        block = self._new_block()
        block.addWidget(text_label(text))
        self.login_page_btn = button(
            'open_login_page', self.tr('Open the login page'), 'log-in', 'primary', is_large=True
        )
        self.normal_browser_btn = button(
            'open_normal_browser', self.tr('Log in with my normal browser'), 'globe', is_large=True
        )
        self._main_way = self.login_page_btn, 'log-in'
        self.login_page_btn.setAccessibleDescription(text)
        row = FlowRow()
        message = Message()
        for way, way_btn in (
            (LoginWay.LOGIN_PAGE, self.login_page_btn),
            (LoginWay.NORMAL_BROWSER, self.normal_browser_btn),
        ):
            row.add(way_btn)
            self._register(way, way_btn, message)
        block.addWidget(row)
        block.addWidget(message)

    def _build_password_fields(self, are_ways_above: bool) -> QWidget:
        fields = QWidget()
        layout = QVBoxLayout(fields)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE)
        if are_ways_above:
            layout.addWidget(text_label(self.tr('Or enter your user name for Moodle'), 'label'))
        self.username_input = QLineEdit()
        layout.addLayout(field('username', self.tr('User name'), self.username_input))
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        help_text = self.tr('It goes only to this Moodle and is not saved.')
        layout.addLayout(field('password', self.tr('Password'), self.password_input, help_text))
        for line in (self.username_input, self.password_input):
            line.returnPressed.connect(self._on_log_in)
        self.login_btn = button('log_in', self.tr('Log in'), 'log-in', 'primary', is_large=True)
        self.login_btn.clicked.connect(self._on_log_in)
        row = FlowRow()
        row.add(self.login_btn)
        self.forgotten_btn = button('forgotten_password', self.tr('Forgot your password?'), kind='flat')
        self.forgotten_btn.clicked.connect(
            lambda: self._open_outside(self.forgotten_btn, self._site_check.forgotten_password_url)
        )
        row.add(self.forgotten_btn)
        self.forgotten_btn.setVisible(bool(self._site_check.forgotten_password_url))
        layout.addWidget(row)
        self.password_message = Message()
        self.open_moodle_btn = button('open_moodle', self.tr('Open Moodle'), 'globe')
        self.open_moodle_btn.clicked.connect(
            lambda: self._open_outside(self.open_moodle_btn, self._site_check.site.url_for_links)
        )
        self.open_moodle_btn.hide()
        layout.addWidget(self.password_message)
        layout.addWidget(self.open_moodle_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.way_buttons += [self.login_btn, self.forgotten_btn]
        self._message_of[self.login_btn] = self.password_message
        return fields

    def _add_other_ways(self) -> None:
        self.others_btn = button('other_ways', self.tr('Other ways to log in'), kind='flat')
        self.others_btn.clicked.connect(lambda: self._show_others(self._are_others_hidden()))
        self.form.content.addWidget(self.others_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self._others = QWidget()
        rows = QVBoxLayout(self._others)
        rows.setContentsMargins(0, 0, 0, 0)
        message = Message()
        for way, name, icon, text in (
            (
                LoginWay.LOGIN_PAGE,
                self.tr('Login page of this Moodle'),
                'landmark',
                self.tr('If you log in on a page of your university in the browser.'),
            ),
            (
                LoginWay.NORMAL_BROWSER,
                self.tr('Log in with my normal browser'),
                'globe',
                self.tr('If the login does not work in this window.'),
            ),
            (
                LoginWay.PASSWORD,
                self.tr('User name and password'),
                'user',
                self.tr('If you have a password for Moodle itself.'),
            ),
            (
                LoginWay.TOKEN,
                self.tr('With a token'),
                'key-round',
                self.tr('Only if you already have a key for the Moodle app.'),
            ),
        ):
            if way not in self._ways.others:
                continue
            way_btn = button(f'other_way_{way.value.replace(" ", "_")}', name, icon)
            way_btn.setAccessibleDescription(text)
            self._register(way, way_btn, message)
            row = QVBoxLayout()
            row.setSpacing(GAP_BELOW_A_LABEL)
            row.addWidget(way_btn, 0, Qt.AlignmentFlag.AlignLeft)
            row.addWidget(text_label(text, 'help'))
            rows.addLayout(row)
        rows.addWidget(message)
        self.form.content.addWidget(self._others)
        if LoginWay.PASSWORD in self._ways.others:
            self.password_fields = self._build_password_fields(are_ways_above=False)
            self.password_fields.hide()
            self.form.content.addWidget(self.password_fields)

    def _register(self, way: LoginWay, way_btn: QPushButton, message: Message) -> None:
        way_btn.clicked.connect(lambda: self._choose(way))
        self.way_buttons.append(way_btn)
        self._button_of[way] = way_btn
        self._message_of[way_btn] = message

    def _new_block(self) -> QVBoxLayout:
        block = QVBoxLayout()
        block.setSpacing(SPACE)
        self.form.content.addLayout(block)
        return block

    # --- What the page shows ---

    def begin(self, last_way: LoginWay | None = None, provider_id: int = 0) -> None:
        "Call it when the page is shown. The way of the last login is ready."
        self.form.show_top()
        self._focus_way(last_way, provider_id)
        site_check = self._site_check
        announce(
            self,
            ' '.join(
                filter(
                    None,
                    (
                        self.tr('Found: {}, {}.').format(site_check.name, site_check.host),
                        self.address_warning.text(),
                        self.news.text(),
                    ),
                )
            ),
        )

    def _focus_way(self, way: LoginWay | None, provider_id: int) -> None:
        if way is LoginWay.PASSWORD:
            self.show_password()
            return
        wanted = self.button_of_provider(provider_id) if way is LoginWay.PROVIDER else self._button_of.get(way)
        if wanted is None:
            first = self._ways.usual[0]
            wanted = self.username_input if first is LoginWay.PASSWORD else self.way_buttons[0]
        elif way in self._ways.others:
            self._show_others(True, is_announced=False)
        wanted.setFocus()

    def show_password(self) -> None:
        if LoginWay.PASSWORD in self._ways.others:
            self._show_others(True, is_announced=False)
            self._others.hide()
            self.password_fields.show()
            self._fit_main_button()
        self.username_input.setFocus()

    def _are_others_hidden(self) -> bool:
        is_password_shown_there = LoginWay.PASSWORD in self._ways.others and not self.password_fields.isHidden()
        return self._others.isHidden() and not is_password_shown_there

    def _show_others(self, are_shown: bool, is_announced: bool = True) -> None:
        self._others.setVisible(are_shown)
        if LoginWay.PASSWORD in self._ways.others:
            self.password_fields.hide()
            self._fit_main_button()
        name = self.tr('Other ways to log in, open') if are_shown else self.tr('Other ways to log in, closed')
        self.others_btn.setAccessibleName(name)
        if is_announced:
            announce(self, self.tr('Opened') if are_shown else self.tr('Closed'))
            if are_shown:
                # On macOS a click gives a button no focus, and the page follows only the focus.
                self.others_btn.setFocus()
                self.form.follow(self.others_btn, until=self._others)

    def _fit_main_button(self) -> None:
        "Only one is filled."
        if self._main_way is not None:
            are_fields_shown = not self.password_fields.isHidden()
            set_button_look(*self._main_way, '' if are_fields_shown else 'primary')

    def button_of(self, way: LoginWay) -> QPushButton | None:
        return self._button_of.get(way)

    # --- What the user does ---

    def _choose(self, way: LoginWay) -> None:
        if way is LoginWay.PASSWORD:
            self.show_password()
        elif way is LoginWay.TOKEN:
            self.token_wanted.emit()
        elif way is LoginWay.LOGIN_PAGE:
            self.login_page_wanted.emit()
        else:
            self.normal_browser_wanted.emit()

    def _on_log_in(self) -> None:
        # Enter in a field does not look at the disabled button.
        if self._is_running:
            return
        username, password = self.username_input.text().strip(), self.password_input.text()
        self.clear_messages()
        if not username or not password:
            self._show_problem(
                self.password_message,
                self.tr('Enter your user name and your password.'),
                self.password_input if username else self.username_input,
            )
            return
        self.show_running(self.login_btn, self.tr('Logging in...'))
        self.password_message.show_text(self.tr('Logging in...'), 'info')
        self.password_entered.emit(username, password)

    def _open_outside(self, pressed: QPushButton, address: str) -> None:
        if not open_link(address):
            text = self.tr('Your browser did not open. Open your Moodle there yourself to change your password.')
            self._show_problem(self.password_message, text, pressed)

    # --- What became of it ---

    def show_running(self, pressed: QPushButton | None, text: str = '') -> None:
        "Everything waits, because two logins at the same time would replace each other's token. None at the end"
        self._is_running = pressed is not None
        controls = [self.other_address_btn, self.others_btn, *self.way_buttons]
        if self.back_to_files_btn is not None:
            controls.append(self.back_to_files_btn)
        if pressed is not None:
            self._pressed, self._text_before = pressed, pressed.text()
            pressed.setText(text)
        elif self._pressed is not None:
            self._pressed.setText(self._text_before)
            self._pressed = None
        for control in controls:
            control.setEnabled(not self._is_running)
        for line in (self.username_input, self.password_input):
            line.setReadOnly(self._is_running)

    _pressed: QPushButton | None = None
    _text_before = ''

    def clear_messages(self) -> None:
        self.news.clear()
        self.open_moodle_btn.hide()
        for message in self._message_of.values():
            message.clear()

    def show_failed_password(self, kind: LoginFailureKind, error: Exception) -> None:
        self.show_running(None)
        if kind is LoginFailureKind.WRONG_PASSWORD:
            self._show_problem(self.password_message, self._explain_wrong_password(), self.password_input)
            return
        needs_the_browser = kind is LoginFailureKind.PASSWORD_TO_CHANGE
        self.open_moodle_btn.setVisible(needs_the_browser)
        focused = self.open_moodle_btn if needs_the_browser else self.login_btn
        self.show_failure(self.login_btn, kind, error, focused)

    def _explain_wrong_password(self) -> str:
        if self._ways.usual[0] is LoginWay.PASSWORD:
            return self.tr(
                'Moodle does not know this combination of user name and password. If you normally log in on a page of'
                ' your university, open "Other ways to log in".'
            )
        return self.tr(
            'Moodle does not know this combination of user name and password. If you normally log in on a page of your'
            ' university, use the button above.'
        )

    def show_failure(
        self, pressed: QPushButton, kind: LoginFailureKind, error: Exception, focused: QWidget | None = None
    ) -> None:
        self.show_running(None)
        message = self._message_of[pressed]
        if kind is LoginFailureKind.NOT_SAVED:
            message.show_failed_save(error)
        else:
            message.show_text(explain_failed_login(kind, error), 'error')
        self._follow(message, focused or pressed)

    def show_problem(self, pressed: QPushButton, text: str) -> None:
        self.show_running(None)
        self._show_problem(self._message_of[pressed], text, pressed)

    def _show_problem(self, message: Message, text: str, focused: QWidget) -> None:
        message.show_text(text, 'error')
        self._follow(message, focused)

    def _follow(self, message: Message, focused: QWidget) -> None:
        focused.setFocus()
        self.form.follow(focused, until=message)

    def message_of(self, pressed: QPushButton) -> Message:
        return self._message_of[pressed]
