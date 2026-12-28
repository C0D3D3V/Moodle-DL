from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout

from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.theme import ICON_OF_AN_EMPTY_LIST, SPACE_LARGE, SPACE_SMALL, icon_size, set_kind
from moodle_dl.gui.widgets.forms import text_label


class EmptyState(QFrame):
    "Stands in place of a list that has no entries, and says why."

    def __init__(self) -> None:
        super().__init__()
        set_kind(self, 'card')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE_SMALL)
        layout.addStretch()
        self._icon = QLabel()
        layout.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignHCenter)
        self._title = text_label('', 'heading')
        self._text = text_label('', 'help')
        for label in (self._title, self._text):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(label)
        layout.addStretch()

    def show_reason(self, icon: str, color_role: str, title: str, text: str) -> None:
        set_label_icon(self._icon, icon, color_role, icon_size(ICON_OF_AN_EMPTY_LIST))
        self._title.setText(title)
        self._text.setText(text)
