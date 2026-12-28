from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget


class FakeWebLoginView(QWidget):
    "The browser of the login without web pages. A test sends the signals."

    answer_received = Signal(str)
    page_shown = Signal()
    google_shown = Signal()
    login_not_offered = Signal()
    only_password_can_help = Signal()
    unencrypted_page_refused = Signal()
    browser_stopped = Signal()

    def __init__(self, web_login, accept_any_certificate, parent=None):
        super().__init__(parent)
        self.web_login = web_login
        self.accept_any_certificate = accept_any_certificate
        self.is_open = False

    def set_accessible_name(self, name):
        self.setAccessibleName(name)

    def open(self):
        self.is_open = True

    def close_pages(self):
        self.is_open = False
        self.web_login.end()
        self.deleteLater()
