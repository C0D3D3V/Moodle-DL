from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.widgets.message import Message


class ExpiredLoginMessage(Message):
    "The way to a new login. After it, the page Download scans."

    new_login_wanted = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.new_login_btn = button('log_in_again', self.tr('Log in again'), 'log-in', 'primary')
        self.new_login_btn.clicked.connect(self.new_login_wanted)
        self.add_button(self.new_login_btn)

    def show_before_a_scan(self) -> None:
        self.show_text(self.tr('Your login has expired. Log in again, then the scan continues.'), 'error')

    def show_after_a_download(self) -> None:
        self.show_text(
            self.tr('Your login has expired. Log in again, then a new scan finds the files that failed.'), 'error'
        )
