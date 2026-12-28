from PySide6.QtGui import QKeySequence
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
        self.message = Message()
        row.addWidget(self.message, 1)
        row.addStretch()
        self.save_btn: QPushButton = button(name, save_text, 'save', 'primary')
        shortcut = QKeySequence(SAVE_KEY).toString(QKeySequence.SequenceFormat.NativeText)
        self.save_btn.setToolTip(shortcut)
        hint = QLabel(shortcut)
        set_kind(hint, 'help')
        row.addWidget(hint)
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
