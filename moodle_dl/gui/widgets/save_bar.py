from collections.abc import Callable

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QBoxLayout,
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
from moodle_dl.gui.widgets.page_scroll import bring_into_sight

SAVE_KEY = 'Ctrl+S'


_LETTERS_BESIDE_THE_BUTTON = 40


def on_changes_in(page: QWidget, react: Callable[[], None]) -> None:
    "Calls `react` when a control of the page gets another value."
    for toggle in page.findChildren(QAbstractButton):
        if toggle.isCheckable():
            toggle.toggled.connect(lambda _is_checked: react())
    for text_field in (*page.findChildren(QLineEdit), *page.findChildren(QTextEdit)):
        text_field.textChanged.connect(lambda *_text: react())
    for number_field in page.findChildren(QSpinBox):
        number_field.valueChanged.connect(lambda _value: react())
    for choice in page.findChildren(QComboBox):
        choice.currentIndexChanged.connect(lambda _index: react())


class SaveBar(QFrame):
    """
    Stays below a page that scrolls. The message disappears with the next change on the page. It stands beside the
    button, or above it if there is not enough room.
    """

    def __init__(self, name: str, save_text: str) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE)
        layout.addWidget(separator())
        shortcut = key_text(SAVE_KEY)
        self._hint = QLabel(self.tr('Shortcut: {}').format(shortcut))
        set_kind(self._hint, 'help')
        self.message = Message(is_as_wide_as_its_text=True)
        self.message.text_changed.connect(self._on_message)
        information = QHBoxLayout()
        information.addWidget(self._hint)
        information.addWidget(self.message, 1)
        information.addStretch()
        self._row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._row.addLayout(information, 1)
        self.save_btn: QPushButton = button(name, save_text, 'save', 'primary')
        self.save_btn.setToolTip(shortcut)
        self._row.addWidget(self.save_btn, 0, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(self._row)

    def _on_message(self, text: str) -> None:
        self._hint.setHidden(bool(text))
        self._arrange()
        if text:
            bring_into_sight(self.message)

    def _arrange(self) -> None:
        information = self.message if self.message.text() else self._hint
        needed = information.minimumSizeHint().width()
        if information is self.message:
            readable = _LETTERS_BESIDE_THE_BUTTON * self.fontMetrics().averageCharWidth()
            needed = max(needed, min(readable, self.message.maximumWidth()))
        has_room = needed + self._row.spacing() + self.save_btn.sizeHint().width() <= self.width()
        direction = QBoxLayout.Direction.LeftToRight if has_room else QBoxLayout.Direction.TopToBottom
        if direction != self._row.direction():
            self._row.setDirection(direction)

    def minimumSizeHint(self) -> QSize:
        "The width of the widest part, otherwise the page would never get narrow enough to put them below each other."
        parts = [part for part in (self._hint, self.message, self.save_btn) if not part.isHidden()]
        return QSize(max(part.minimumSizeHint().width() for part in parts), super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange()

    def clear_message_on_changes_in(self, page: QWidget) -> None:
        on_changes_in(page, self.message.clear)
