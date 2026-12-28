"The steps of a login in the browser of the system. At the end, the user copies a link from there into the window."

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QClipboard, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QLineEdit, QPushButton, QVBoxLayout, QWidget

from moodle_dl.core.web_login import WebAnswerProblem, WebLogin
from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.browser_check import BrowserFault
from moodle_dl.gui.open_link import open_link
from moodle_dl.gui.theme import SPACE, SPACE_SMALL, WIDEST_FORM
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import GAP_BELOW_A_LABEL, LabelWithInfo, button, field, text_label
from moodle_dl.gui.widgets.info import InfoButton
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import PageScroll


class NormalBrowserLogin(QWidget):
    "For one visit. Its link fits only the login that it shows, however often the pages are opened."

    left = Signal()
    link_entered = Signal(str)

    def __init__(self, web_login: WebLogin, fault: BrowserFault | None = None) -> None:
        "@param fault: Why the built-in browser is not used. None if the user chose this way."
        super().__init__()
        self._web_login = web_login
        self._open_buttons: list[QPushButton] = []
        self._number_of_steps = 0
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
        self._scroll.content.addWidget(self.reason)
        if web_login.shows_an_error_first:
            self._add_step_that_prepares()
        self._add_step_that_logs_in()
        self._add_step_that_copies()
        self._add_step_that_pastes()
        self._scroll.content.addStretch()

    def begin(self) -> None:
        "Call it when the page is shown."
        self._open_buttons[0].setFocus()
        announce(self, ' '.join(filter(None, (self._title.text() + '.', self.reason.text()))))

    # --- Steps ---

    def _explain(self, fault: BrowserFault) -> str:
        if fault is BrowserFault.STOPPED:
            return self.tr('The built-in browser has stopped. Your normal browser works too.')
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
            'start_address',
        )

    def _add_step_that_logs_in(self) -> None:
        if self._web_login.shows_an_error_first:
            text = self.tr(
                'Log in there as usual. If you are already logged in, log out in Moodle first and begin again at 1.'
            )
            address = 'login_address'
        else:
            text, address = self.tr('Log in there as usual.'), 'start_address'
        self._add_page_to_open(
            self.tr('Open the login page and log in'),
            text,
            button('open_login_page_outside', self.tr('Open the login page'), 'globe'),
            address,
        )

    def _add_page_to_open(self, title: str, text: str, open_btn: QPushButton, address: str) -> None:
        "@param address: The name of the attribute, because a new login has other addresses."
        step = self._new_step()
        step.addWidget(text_label(self._numbered(title), 'label'))
        step.addWidget(text_label(text))
        copy_btn = button(f'copy_{address}', self.tr('Copy address'), kind='flat')
        copy_btn.setAccessibleName(f'{copy_btn.text()}: {title}')
        copy_btn.clicked.connect(lambda: self._copy_address(getattr(self._web_login, address)))
        open_btn.setAccessibleDescription(text)
        open_btn.clicked.connect(lambda: self._open_address(getattr(self._web_login, address), copy_btn))
        self._open_buttons.append(open_btn)
        row = FlowRow()
        row.add(open_btn)
        row.add(copy_btn)
        step.addWidget(row)

    def _add_step_that_copies(self) -> None:
        more = self.tr(
            'In some browsers the entry is called "Copy link address". With the keyboard: go to the link with Tab, then'
            ' press the menu key or Shift+F10. On a Mac: hold Control and click. The page can also say that your'
            ' registration has been confirmed. That means nothing here.'
        )
        if self._web_login.shows_an_error_first:
            more_if_no_link = self.tr(
                'You have 15 minutes from step 1 on. The link does not appear if your Moodle asks for a second code'
                ' after the password, or if it is an old version. If you have no password for Moodle itself, only the'
                ' support of your university can help: in Moodle, the setting "Type of login" of the mobile app has to'
                ' be "Via a browser window".'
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
        step.addWidget(
            text_label(
                self.tr(
                    'Then a page with the link "Click here if the app does not open automatically" appears. Click it'
                    ' with the right mouse button and choose "Copy link". If the browser wants to open an app, cancel'
                    ' that.'
                )
            )
        )
        if self._web_login.shows_an_error_first:
            self.no_link_text = text_label(
                self.tr(
                    'No link? Then log out in Moodle and try once more from 1. If it does not appear then either, this'
                    ' way does not work with your Moodle: go back and choose user name and password.'
                )
            )
            step.addSpacing(SPACE - 2 * GAP_BELOW_A_LABEL)
            step.addWidget(self.no_link_text)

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
        self.status = Message()
        self._scroll.content.addWidget(self.status)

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
        if not link.strip():
            self._show_error(self.tr('Paste the copied link first.'), self.link_input)
            return
        self._show_running(True)
        self.status.show_text(self.tr('Logging in...'), 'info')
        self.link_entered.emit(link)

    # --- What became of the link ---

    def _show_running(self, is_running: bool) -> None:
        for control in (self.back_btn, self.paste_btn, self.login_btn, *self._open_buttons):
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

    def show_failure(self, text: str) -> None:
        self._show_running(False)
        self._show_error(text, self.login_btn)

    def _show_error(self, text: str, control: QWidget) -> None:
        self.status.show_text(text, 'error')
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
