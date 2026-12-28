import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtWidgets import QVBoxLayout, QWidget

from moodle_dl.core.web_login import WebLogin
from moodle_dl.gui.theme import SPACE
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import button, set_button_look
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.workers import explain_missing_encryption

try:
    from moodle_dl.gui.web_login_view import WebLoginView

    IS_INSTALLED = True
except ImportError as error:
    # Otherwise a library of the system is missing, and the browser does not start.
    IS_INSTALLED = not isinstance(error, ModuleNotFoundError)
    logging.debug('The built-in browser can not be loaded: %s', error)
    WebLoginView = None


class BuiltInBrowserLogin(QWidget):
    "The web pages of a login in the window, with the buttons and the message above them."

    left = Signal()
    answer_received = Signal(str)
    normal_browser_wanted = Signal()
    password_wanted = Signal()
    browser_stopped = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.web_view: QWidget | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE, SPACE, SPACE, SPACE)
        self._buttons = FlowRow()
        self.back_btn = button('back', self.tr('Back'), 'arrow-left')
        self.back_btn.setShortcut(QKeySequence(Qt.Key.Key_Escape))
        self.back_btn.clicked.connect(self.left)
        self._buttons.add(self.back_btn)
        self.support_btn = button('copy_text_for_support', self.tr('Copy a text for the support'), kind='flat')
        self.support_btn.clicked.connect(self._copy_text_for_support)
        self._buttons.add_at_the_right(self.support_btn)
        self.password_btn = button(
            'use_password', self.tr('Log in with user name and password'), 'user', kind='primary'
        )
        self.password_btn.clicked.connect(self.password_wanted)
        self._buttons.add_at_the_right(self.password_btn)
        self.normal_browser_btn = button('use_normal_browser', self.tr('Log in with my normal browser'), 'globe')
        self.normal_browser_btn.clicked.connect(self.normal_browser_wanted)
        self._buttons.add_at_the_right(self.normal_browser_btn)
        layout.addWidget(self._buttons)
        self.message = Message()
        layout.addWidget(self.message)
        self._place_of_the_web_view = QVBoxLayout()
        layout.addLayout(self._place_of_the_web_view, 1)

    def open(self, web_login: WebLogin, accept_any_certificate: bool) -> None:
        self.close_browser()
        view = WebLoginView(web_login, accept_any_certificate)
        view.set_accessible_name(self.tr('Login page of your university'))
        view.answer_received.connect(self._on_answer_received)
        view.page_shown.connect(self._explain_login)
        view.google_shown.connect(self._advise_against_google)
        view.login_not_offered.connect(self._advise_normal_browser)
        view.only_password_can_help.connect(self._advise_password)
        view.unencrypted_page_refused.connect(self._warn_of_unencrypted_page)
        view.browser_stopped.connect(self.browser_stopped)
        self.web_view = view
        self._place_of_the_web_view.addWidget(view)
        self.message.show_text(self.tr('The login page is loading...'), 'info')
        self._offer_password(False)
        self._offer_normal_browser()
        view.setFocus()
        view.open()

    def close_browser(self) -> None:
        if self.web_view is None:
            return
        self._place_of_the_web_view.removeWidget(self.web_view)
        self.web_view.close_pages()
        self.web_view = None
        self._set_can_leave(True)

    def _on_answer_received(self, answer: str) -> None:
        self.message.show_text(self.tr('Logged in. Moodle-DL checks the answer...'), 'info')
        # The tokens are about to be saved, so there is no other way any more.
        self._set_can_leave(False)
        self.answer_received.emit(answer)

    def _set_can_leave(self, can_leave: bool) -> None:
        for control in (self.back_btn, self.support_btn, self.password_btn, self.normal_browser_btn):
            control.setEnabled(can_leave)

    def _explain_login(self) -> None:
        self._offer_normal_browser()
        self.message.show_text(self.tr('Log in on the page of your university. Moodle-DL continues by itself.'), 'info')

    def _advise_against_google(self) -> None:
        self._offer_normal_browser(is_advised=True)
        self.message.show_text(
            self.tr('Google often refuses the login in this window. Log in with your normal browser.'), 'warning'
        )

    def _advise_normal_browser(self) -> None:
        self._offer_normal_browser()
        self.message.show_text(
            self.tr(
                'The page did not load, or this Moodle does not offer this way. Go back and check the address, or log'
                ' in with your normal browser.'
            ),
            'warning',
        )

    def _advise_password(self) -> None:
        self._offer_password(True)
        self.message.show_text(
            self.tr(
                'This Moodle does not let Moodle-DL in after this login, and your normal browser would not change that.'
                ' Log in with user name and password. If you have no password for Moodle itself, only the support of'
                ' your university can help.'
            ),
            'warning',
        )

    def _warn_of_unencrypted_page(self) -> None:
        self.message.show_text(explain_missing_encryption(), 'error')

    def _offer_normal_browser(self, is_advised: bool = False) -> None:
        set_button_look(self.normal_browser_btn, 'globe', 'primary' if is_advised else '')

    def _offer_password(self, is_offered: bool) -> None:
        "In place of the normal browser"
        had_focus = self.normal_browser_btn.hasFocus()
        self.normal_browser_btn.setVisible(not is_offered)
        self.support_btn.setVisible(is_offered)
        self.password_btn.setVisible(is_offered)
        if is_offered and had_focus:
            self.password_btn.setFocus()

    def _copy_text_for_support(self) -> None:
        QGuiApplication.clipboard().setText(
            self.tr(
                'Hello, I would like to use our Moodle ({}) with an app, but the login in the browser does not come'
                ' back to the app. Could you set "Type of login" to "Via a browser window"? In Moodle it is in the site'
                ' administration under "Mobile app", "Mobile authentication". Then it also works with a second factor.'
                ' Thank you.'
            ).format(self.web_view.web_login.site.url_for_links)
        )
        self.message.show_text(self.tr('Copied. Send it to the support of your university.'), 'info')
