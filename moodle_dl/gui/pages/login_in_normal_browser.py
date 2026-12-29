"The steps of a login in the browser of the system. At the end, the user copies a link from there into the window."

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QClipboard, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QLineEdit, QPushButton, QVBoxLayout, QWidget

from moodle_dl.core.web_login import WebAnswerProblem, WebLogin, looks_like_an_answer
from moodle_dl.failures import LoginFailureKind
from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.browser_check import BrowserFault
from moodle_dl.gui.open_link import open_link
from moodle_dl.gui.pages.login_texts import explain_failed_login
from moodle_dl.gui.pages.text_for_support import copy_text_for_support
from moodle_dl.gui.theme import SPACE, SPACE_SMALL, WIDEST_FORM
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import GAP_BELOW_A_LABEL, LabelWithInfo, button, field, separator, text_label
from moodle_dl.gui.widgets.info import InfoButton
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import PageScroll


class NormalBrowserLogin(QWidget):
    "For one visit. Its link fits only the login that it shows, however often the pages are opened."

    left = Signal()
    link_entered = Signal(str)
    password_wanted = Signal()

    def __init__(self, web_login: WebLogin, fault: BrowserFault | None = None, is_google: bool = False) -> None:
        """
        @param fault: Why the built-in browser is not used. None if the user chose this way.
        @param is_google: The login is one of Google, which refuses the built-in browser.
        """
        super().__init__()
        self._web_login = web_login
        self._open_buttons: list[QPushButton] = []
        self._number_of_steps = 0
        # Only of a Moodle that may never show the link
        self.password_btn: QPushButton | None = None
        self._logout_buttons: list[QPushButton] = []
        self._support_message = Message(self)
        self.status = Message(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE, SPACE, SPACE, SPACE)
        self.back_btn = button('back', self.tr('Back'), 'arrow-left')
        self.back_btn.clicked.connect(self.left)
        layout.addWidget(self.back_btn, 0, Qt.AlignmentFlag.AlignLeft)
        # Not the shortcut of the button, because an open explanation closes first.
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self._on_escape)

        self._scroll = PageScroll()
        self._scroll.widget().setMaximumWidth(WIDEST_FORM)
        layout.addWidget(self._scroll, 1)
        self._title = text_label(self.tr('Log in with my normal browser'), 'headline')
        self._scroll.content.addWidget(self._title)
        self.reason = Message()
        if fault is not None:
            self.reason.show_text(self._explain(fault), 'info', is_announced=False)
        elif is_google:
            text = self.tr('Google often refuses the login in this window. Log in with your normal browser.')
            self.reason.show_text(text, 'info', is_announced=False)
        self._scroll.content.addWidget(self.reason)
        if web_login.shows_an_error_first:
            self._add_step_that_prepares()
        self._add_step_that_logs_in()
        self._add_step_that_copies()
        self._add_step_that_pastes()
        if web_login.shows_an_error_first:
            self._add_help_without_a_link()
        self._scroll.content.addStretch()

    def begin(self) -> None:
        "Call it when the page is shown."
        self._open_buttons[0].setFocus()
        announce(self, ' '.join(filter(None, (self._title.text() + '.', self.reason.text()))))

    # --- Steps ---

    def _explain(self, fault: BrowserFault) -> str:
        if fault is BrowserFault.STOPPED:
            return self.tr('The built-in browser has stopped. Your normal browser works too.')
        if fault is BrowserFault.TOO_SLOW:
            return self.tr(
                'The login page can not open in this window, because the built-in browser takes too long to start at'
                ' the moment. Your normal browser works too.'
            )
        if fault is BrowserFault.NOT_INSTALLED:
            return self.tr(
                'The login page can not open in this window, because PySide6-WebEngine is not installed. Your normal'
                ' browser works too.'
            )
        return self.tr(
            'The login page can not open in this window, because the built-in browser does not start on this computer.'
            ' Your normal browser works too.'
        )

    def _numbered(self, title: str) -> str:
        "The number is a part of the text, so that a screen reader says it."
        self._number_of_steps += 1
        return f'{self._number_of_steps}. {title}'

    def _add_step_that_prepares(self) -> None:
        self._add_page_to_open(
            self.tr('Prepare Moodle'),
            self.tr(
                'A page with an error appears: "Plugin not enabled or configured". That is expected here. Then come'
                ' back to this window.'
            ),
            button('open_moodle', self.tr('Open Moodle'), 'globe'),
            'copy_address_of_moodle',
            lambda: self._web_login.start_address,
        )

    def _add_step_that_logs_in(self) -> None:
        if self._web_login.shows_an_error_first:
            text = self.tr('Log in there as usual. If you are already logged in, log out first and begin again at 1.')
        else:
            text = self.tr('Log in there as usual.')
        row = self._add_page_to_open(
            self.tr('Open the login page and log in'),
            text,
            button('open_login_page_outside', self.tr('Open the login page'), 'globe'),
            'copy_address_of_login_page',
            self._address_of_login_page,
        )
        if self._web_login.shows_an_error_first:
            row.add(self._build_logout_button('open_logout_page', self.status))

    def _address_of_login_page(self) -> str:
        login = self._web_login
        return login.login_address if login.shows_an_error_first else login.start_address

    def _add_page_to_open(
        self, title: str, text: str, open_btn: QPushButton, name_of_copy_btn: str, get_address: Callable[[], str]
    ) -> FlowRow:
        "@param get_address: Asked at each click, because a new login has other addresses."
        step = self._new_step()
        step.addWidget(text_label(self._numbered(title), 'label'))
        step.addWidget(text_label(text))
        copy_btn = button(name_of_copy_btn, self.tr('Copy address'), kind='flat')
        copy_btn.setAccessibleName(f'{copy_btn.text()}: {title}')
        copy_btn.clicked.connect(lambda: self._copy_address(get_address()))
        open_btn.setAccessibleDescription(text)
        open_btn.clicked.connect(lambda: self._open_address(get_address(), copy_btn))
        self._open_buttons.append(open_btn)
        row = FlowRow()
        row.add(open_btn)
        row.add(copy_btn)
        step.addWidget(row)
        return row

    def _build_logout_button(self, name: str, message: Message) -> QPushButton:
        "@param message: Shows that no browser opened"
        logout_btn = button(name, self.tr('Open the page to log out'), 'log-out', 'flat')
        logout_btn.clicked.connect(lambda: self._open_page_to_log_out(logout_btn, message))
        self._logout_buttons.append(logout_btn)
        return logout_btn

    def _open_page_to_log_out(self, pressed: QPushButton, message: Message) -> None:
        self.status.clear()
        self._support_message.clear()
        if open_link(self._web_login.logout_address):
            return
        text = self.tr('Your browser did not open. Open your Moodle there yourself, log out and begin again at 1.')
        message.show_text(text, 'error')
        pressed.setFocus()
        self._scroll.follow(pressed, until=message)

    def _add_step_that_copies(self) -> None:
        more = self.tr(
            'In some browsers the entry is called "Copy link address". With the keyboard: go to the link with Tab, then'
            ' press the menu key or Shift+F10. On a Mac: hold Control and click. The page can also say that your'
            ' registration has been confirmed. That means nothing here.'
        )
        if self._web_login.shows_an_error_first:
            more_if_no_link = self.tr(
                'You have 15 minutes from step 1 on. The link does not appear if your Moodle asks for a second code'
                ' after the password, or if it is an old version. What you can do then stands at the end of this page.'
            )
        else:
            more_if_no_link = self.tr(
                'If no link appears, log out in Moodle and begin again at 1, within 15 minutes. If it still does not'
                ' appear, your Moodle does not offer this way.'
            )
        step = self._new_step()
        step.addLayout(
            LabelWithInfo(
                self._numbered(self.tr('Copy the link')),
                'label',
                'copied_link_help',
                f'{more} {more_if_no_link}',
                gap_below_more=SPACE_SMALL - GAP_BELOW_A_LABEL,
            )
        )
        text = self.tr(
            'Then a page with the link "Click here if the app does not open automatically" appears. Click it with the'
            ' right mouse button and choose "Copy link". If the browser wants to open an app, cancel that.'
        )
        if self._web_login.shows_an_error_first:
            text += ' ' + self.tr('No link appears? Then read on at the end of this page.')
        step.addWidget(text_label(text))

    def _add_step_that_pastes(self) -> None:
        self.link_input = QLineEdit()
        self.link_input.setPlaceholderText('moodlemobile://token=...')
        self.link_input.returnPressed.connect(self._on_log_in)
        self.paste_btn = button('paste_link', self.tr('Paste'))
        self.paste_btn.clicked.connect(self._paste)
        self._scroll.content.addLayout(
            field(
                'copied_link',
                self._numbered(self.tr('Paste the copied link')),
                self.link_input,
                self.tr('Show it to nobody: it opens your account.'),
                self.paste_btn,
            )
        )
        self.login_btn = button('log_in_with_link', self.tr('Log in'), 'log-in', 'primary', is_large=True)
        self.login_btn.clicked.connect(self._on_log_in)
        self._scroll.content.addWidget(self.login_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self._scroll.content.addWidget(self.status)

    def _add_help_without_a_link(self) -> None:
        "The program can not see whether the browser shows the link, so this is always there."
        text = self.tr(
            'Log out in Moodle and try once more from 1. If the link does not appear then either, this way does not'
            ' work with your Moodle. Then log in with user name and password. If you have no password for Moodle'
            ' itself, only the support of your university can help.'
        )
        self._scroll.content.addWidget(separator())
        block = self._new_step()
        block.addWidget(text_label(self.tr('No link?'), 'label'))
        block.addWidget(text_label(text))
        self.password_btn = button('use_password', self.tr('Log in with user name and password'), 'user')
        self.password_btn.clicked.connect(self.password_wanted)
        support_btn = button('copy_text_for_support', self.tr('Copy a text for the support'), kind='flat')
        support_btn.clicked.connect(self._copy_text_for_support)
        row = FlowRow()
        for control in (
            self._build_logout_button('open_logout_page_without_a_link', self._support_message),
            self.password_btn,
            support_btn,
        ):
            control.setAccessibleDescription(text)
            row.add(control)
        block.addWidget(row)
        self._scroll.content.addWidget(self._support_message)

    def _copy_text_for_support(self) -> None:
        if self.status.level == 'info' and self.login_btn.isEnabled():
            # The address is no longer in the clipboard.
            self.status.clear()
        self._support_message.show_text(copy_text_for_support(self._web_login), 'info')
        self._scroll.follow_message(self._support_message)

    def _new_step(self) -> QVBoxLayout:
        step = QVBoxLayout()
        step.setSpacing(GAP_BELOW_A_LABEL)
        self._scroll.content.addLayout(step)
        return step

    # --- What the user does ---

    def _on_escape(self) -> None:
        opened = next((info for info in self.findChildren(InfoButton) if info.is_open()), None)
        if opened is not None:
            opened.click()
        elif self.back_btn.isEnabled():
            self.left.emit()

    def _open_address(self, address: str, copy_btn: QPushButton) -> None:
        if open_link(address):
            self.status.clear()
            return
        self._show_error(
            self.tr('Your browser did not open. Press "Copy address" and open the address yourself.'), copy_btn
        )

    def _copy_address(self, address: str) -> None:
        QGuiApplication.clipboard().setText(address)
        self._support_message.clear()
        self.status.show_text(self.tr('Copied. Open the address in your browser.'), 'info')
        self._scroll.follow_message(self.status)

    def _paste(self) -> None:
        copied = ' '.join(QGuiApplication.clipboard().text().split())
        if not copied:
            self._show_error(self.tr('Nothing is copied yet. Copy the link in your browser first.'), self.link_input)
            return
        # Unlike paste() and clear(), setText() keeps nothing for an undo.
        self.link_input.setText(copied)
        self.status.clear()
        self.login_btn.setFocus()

    def _on_log_in(self) -> None:
        # Enter in the field does not look at the disabled button.
        if not self.login_btn.isEnabled():
            return
        link = self.link_input.text()
        if not link.strip() and looks_like_an_answer(QGuiApplication.clipboard().text()):
            self._paste()
            link = self.link_input.text()
        if not link.strip():
            self._show_error(self.tr('Paste the copied link first.'), self.link_input)
            return
        self._show_running(True)
        self.status.show_text(self.tr('Logging in...'), 'info')
        self.link_entered.emit(link)

    # --- What became of the link ---

    def _show_running(self, is_running: bool) -> None:
        controls = [self.back_btn, self.paste_btn, self.login_btn, *self._open_buttons, *self._logout_buttons]
        if self.password_btn is not None:
            controls.append(self.password_btn)
        for control in controls:
            control.setEnabled(not is_running)
        self.link_input.setReadOnly(is_running)
        self.login_btn.setText(self.tr('Logging in...') if is_running else self.tr('Log in'))

    def show_refused_link(self, problem: WebAnswerProblem) -> None:
        self._show_running(False)
        if problem is WebAnswerProblem.OTHER_LOGIN:
            self._web_login = self._web_login.start_again()
            self.link_input.setText('')
            text = self.tr('This link does not belong to this login. Begin again at 1 and copy the new link.')
            self._show_error(text, self._open_buttons[0])
            return
        if problem is WebAnswerProblem.INCOMPLETE:
            text = self.tr('The link is not complete. Copy it again with a right click, and do not select it by hand.')
        else:
            text = self.tr(
                'This is not the right link, maybe it is the address of the page. Click the link on the page with the'
                ' right mouse button and choose "Copy link".'
            )
        self._show_error(text, self.link_input)
        # The next paste replaces it.
        self.link_input.selectAll()

    def show_failed_login(self, kind: LoginFailureKind, details: str) -> None:
        self._show_running(False)
        if kind is LoginFailureKind.NOT_SAVED:
            self.status.show_failed_save(details)
            self._bring_into_sight(self.login_btn)
        else:
            self._show_error(explain_failed_login(kind, details), self.login_btn)

    def _show_error(self, text: str, control: QWidget) -> None:
        self.status.show_text(text, 'error')
        self._bring_into_sight(control)

    def _bring_into_sight(self, control: QWidget) -> None:
        control.setFocus()
        self._scroll.follow(control, until=self.status)

    @property
    def web_login(self) -> WebLogin:
        return self._web_login

    def remove_link_from_clipboard(self) -> None:
        "It opens the account, and nobody needs it after the login. Something else that was copied stays."
        clipboard = QGuiApplication.clipboard()
        link = ''.join(self.link_input.text().split())
        for mode in (QClipboard.Mode.Clipboard, QClipboard.Mode.Selection):
            if link and ''.join(clipboard.text(mode).split()) == link:
                clipboard.clear(mode)
