from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.theme import SPACE, SPACE_SMALL, set_kind
from moodle_dl.gui.widgets.adaptive import TextLabel

_ICONS = {'info': 'info', 'success': 'circle-check', 'warning': 'triangle-alert', 'error': 'circle-alert'}


class Message(QFrame):
    "A line on the page that says what happened. Hidden while it has no text."

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.level = 'info'
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE, SPACE_SMALL + 2, SPACE, SPACE_SMALL + 2)
        layout.setSpacing(SPACE_SMALL + 2)
        self._icon = QLabel()
        layout.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignTop)
        self._label = TextLabel()
        self._label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._label, 1)
        self.hide()

    def text(self) -> str:
        return self._label.text()

    def show_text(self, text: str, level: str = 'info') -> None:
        "`level` is one of `theme.LEVELS`."
        self.level = level
        self._label.setText(text)
        set_label_icon(self._icon, _ICONS[level], level)
        set_kind(self, f'message {level}')
        self.setAccessibleName(text)
        self.setVisible(bool(text))
        announce(self, text)

    def clear(self) -> None:
        self._label.clear()
        self.setAccessibleName('')
        self.hide()
