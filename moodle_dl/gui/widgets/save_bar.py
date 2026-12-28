from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.gui.i18n import key_text
from moodle_dl.gui.theme import SPACE, set_kind
from moodle_dl.gui.widgets.forms import button, separator
from moodle_dl.gui.widgets.message import Message

SAVE_KEY = 'Ctrl+S'


class SaveBar(QFrame):
    "Stays below a page that scrolls. The message disappears with the next change on the page."

    def __init__(self, name: str, save_text: str) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE)
        layout.addWidget(separator())
        row = QHBoxLayout()
        shortcut = key_text(SAVE_KEY)
        hint = QLabel(self.tr('Shortcut: {}').format(shortcut))
        set_kind(hint, 'help')
        row.addWidget(hint)
        self.message = Message(is_as_wide_as_its_text=True)
        self.message.text_changed.connect(lambda text: hint.setHidden(bool(text)))
        row.addWidget(self.message, 1)
        row.addStretch()
        self.save_btn: QPushButton = button(name, save_text, 'save', 'primary')
        self.save_btn.setToolTip(shortcut)
        row.addWidget(self.save_btn)
        layout.addLayout(row)

    def clear_message_on_changes_in(self, page: QWidget) -> None:
        clear = self.message.clear
        for toggle in page.findChildren(QAbstractButton):
            if toggle.isCheckable():
                toggle.toggled.connect(clear)
        for text_field in (*page.findChildren(QLineEdit), *page.findChildren(QTextEdit)):
            text_field.textChanged.connect(clear)
        for number_field in page.findChildren(QSpinBox):
            number_field.valueChanged.connect(clear)
        for choice in page.findChildren(QComboBox):
            choice.currentIndexChanged.connect(clear)
