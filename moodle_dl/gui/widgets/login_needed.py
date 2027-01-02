from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from moodle_dl.failures import ExpiredLoginError, LoggedOutError, LoginNeededError
from moodle_dl.gui.pages.login_texts import explain_other_address, is_only_for_now
from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.widgets.message import Message


class LoginNeededMessage(Message):
    "The way to a new login. After it, the page Download scans."

    # With the LoginNeededError
    new_login_wanted = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._reason: LoginNeededError = ExpiredLoginError()
        self.new_login_btn = button('log_in_again', self.tr('Log in again'), 'log-in', 'primary')
        self.new_login_btn.clicked.connect(lambda: self.new_login_wanted.emit(self._reason))
        self.add_button(self.new_login_btn)

    def show_before_a_scan(self, reason: LoginNeededError) -> None:
        if isinstance(reason, ExpiredLoginError):
            text = self.tr('Your login has expired. Log in again, then the scan continues.')
        elif isinstance(reason, LoggedOutError):
            text = self.tr('Moodle-DL was logged out somewhere else. Log in again, then the scan continues.')
        else:
            text = self._explain_with(reason, self.tr('Log in again and check the address, then the scan continues.'))
        self._show(reason, text)

    def show_after_a_download(self, reason: LoginNeededError) -> None:
        if isinstance(reason, ExpiredLoginError):
            text = self.tr('Your login has expired. Log in again, then a new scan finds the files that failed.')
        elif isinstance(reason, LoggedOutError):
            text = self.tr(
                'Moodle-DL was logged out somewhere else. Log in again, then a new scan finds the files that failed.'
            )
        else:
            text = self._explain_with(
                reason,
                self.tr('Log in again and check the address, then a new scan finds the files that failed.'),
            )
        self._show(reason, text)

    def _explain_with(self, reason: LoginNeededError, way_on: str) -> str:
        if is_only_for_now(reason):
            way_on = self.tr('If it stays like that, log in again and check the address.')
        return f'{explain_other_address(reason)} {way_on}'

    def _show(self, reason: LoginNeededError, text: str) -> None:
        self._reason = reason
        self.show_text(text, 'error')
