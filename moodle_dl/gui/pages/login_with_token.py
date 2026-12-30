from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QLineEdit, QVBoxLayout, QWidget

from moodle_dl.core.login import is_complete_token
from moodle_dl.gui.theme import SPACE, WIDEST_FORM
from moodle_dl.gui.widgets.forms import button, field, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.moodle_card import MoodleCard
from moodle_dl.gui.widgets.page_scroll import PageScroll


class TokenLogin(QWidget):
    "For one visit, so no token stays in its fields."

    left = Signal()
    # The private one can be empty.
    token_entered = Signal(str, str)

    def __init__(self, card: MoodleCard) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE, SPACE, SPACE, SPACE)
        self.back_btn = button('back', self.tr('Back'), 'arrow-left')
        self.back_btn.clicked.connect(self.left)
        layout.addWidget(self.back_btn, 0, Qt.AlignmentFlag.AlignLeft)
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self.back_btn.click)
        self._scroll = PageScroll()
        self._scroll.widget().setMaximumWidth(WIDEST_FORM)
        layout.addWidget(self._scroll, 1)
        page = self._scroll.content
        page.addWidget(text_label(self.tr('Log in with a token'), 'headline'))
        page.addWidget(card)
        self.token_input = QLineEdit()
        self.token_input.setPlaceholderText(self.tr('Paste your Moodle token here'))
        help_text = self.tr('32 letters and digits. Whoever has it can get into your account.')
        page.addLayout(field('token', self.tr('Token'), self.token_input, help_text))
        self.private_token_input = QLineEdit()
        help_text = self.tr('Optional. 64 letters and digits. Some files and videos need it.')
        page.addLayout(field('private_token', self.tr('Private token'), self.private_token_input, help_text))
        for token_field in (self.token_input, self.private_token_input):
            token_field.returnPressed.connect(self._on_log_in)
        self.login_btn = button('log_in_with_token', self.tr('Log in'), 'log-in', 'primary', is_large=True)
        self.login_btn.clicked.connect(self._on_log_in)
        page.addWidget(self.login_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.status = Message()
        page.addWidget(self.status)
        page.addStretch()

    def begin(self) -> None:
        "Call it when the page is shown."
        self.token_input.setFocus()

    def _on_log_in(self) -> None:
        # Enter in a field does not look at the disabled button.
        if not self.login_btn.isEnabled():
            return
        token = self.token_input.text().strip()
        if not token:
            self.show_error(self.tr('Enter a token.'), is_token_wrong=True)
        elif not is_complete_token(token):
            self.show_error(self.tr('This token is not complete. It has 32 letters and digits.'), is_token_wrong=True)
        else:
            self.show_running(True)
            self.token_entered.emit(token, self.private_token_input.text().strip())

    def show_running(self, is_running: bool) -> None:
        for control in (self.back_btn, self.login_btn):
            control.setEnabled(not is_running)
        for token_field in (self.token_input, self.private_token_input):
            token_field.setReadOnly(is_running)
        self.login_btn.setText(self.tr('Logging in...') if is_running else self.tr('Log in'))
        if is_running:
            self.status.show_text(self.tr('Logging in...'), 'info')
        else:
            self.status.clear()

    def show_error(self, text: str, is_token_wrong: bool) -> None:
        self.show_running(False)
        self.status.show_text(text, 'error')
        self._focus(self.token_input if is_token_wrong else self.login_btn)

    def show_failed_save(self, details: str) -> None:
        self.show_running(False)
        self.status.show_failed_save(details)
        self._focus(self.login_btn)

    def _focus(self, control: QWidget) -> None:
        control.setFocus()
        self._scroll.follow(control, until=self.status)
