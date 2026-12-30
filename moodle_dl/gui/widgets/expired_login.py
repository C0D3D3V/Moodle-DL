from PySide6.QtCore import QCoreApplication, Signal
from PySide6.QtWidgets import QWidget

from moodle_dl.failures import ExpiredLoginError, LoginNeededError, MovedMoodleError
from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.widgets.message import Message


def explain_other_address(reason: LoginNeededError) -> str:
    "Why the login did not go where the Moodle leads to. Without what to do next"
    if isinstance(reason, MovedMoodleError):
        return QCoreApplication.translate('Login', 'Your Moodle is now probably at {}. Nothing was sent there.').format(
            reason.host
        )
    return QCoreApplication.translate(
        'Login',
        'Your Moodle leads to an address without encryption. Others in the same network could read your login. Nothing'
        ' was sent there.',
    )


class ExpiredLoginMessage(Message):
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
        else:
            way_on = self.tr('Log in again and check the address, then the scan continues.')
            text = f'{explain_other_address(reason)} {way_on}'
        self._show(reason, text)

    def show_after_a_download(self, reason: LoginNeededError) -> None:
        if isinstance(reason, ExpiredLoginError):
            text = self.tr('Your login has expired. Log in again, then a new scan finds the files that failed.')
        else:
            way_on = self.tr('Log in again and check the address, then a new scan finds the files that failed.')
            text = f'{explain_other_address(reason)} {way_on}'
        self._show(reason, text)

    def _show(self, reason: LoginNeededError, text: str) -> None:
        self._reason = reason
        self.show_text(text, 'error')
