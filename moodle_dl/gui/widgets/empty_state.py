from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from moodle_dl.gui.accessibility import announce, prefers_reduced_motion
from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.theme import ICON_OF_AN_EMPTY_LIST, SPACE_LARGE, SPACE_SMALL, icon_size, set_kind
from moodle_dl.gui.widgets.forms import text_label

_LETTERS_OF_A_LINE = 62


def _centered(label: QLabel) -> QHBoxLayout:
    row = QHBoxLayout()
    row.addStretch()
    row.addWidget(label, 1000)
    row.addStretch()
    return row


class EmptyState(QFrame):
    "Stands in place of a list that has no entries, and says why."

    def __init__(self, is_card: bool = True) -> None:
        super().__init__()
        if is_card:
            set_kind(self, 'card')
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        self._layout.setSpacing(SPACE_SMALL)
        self._layout.addStretch()
        self._icon = QLabel()
        self._layout.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignHCenter)
        self._title = text_label('', 'headline')
        self._text = text_label('', 'muted')
        for label in (self._title, self._text):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setMaximumWidth(_LETTERS_OF_A_LINE * self.fontMetrics().averageCharWidth())
            # Beside stretches and not with an alignment, which would make the label only as wide as it asks for.
            self._layout.addLayout(_centered(label))
        self._bar = QProgressBar()
        self._bar.setRange(0, 0)
        self._bar.setTextVisible(False)
        self._bar.setFixedWidth(_LETTERS_OF_A_LINE * self.fontMetrics().averageCharWidth() // 2)
        self._bar.hide()
        self._layout.addWidget(self._bar, 0, Qt.AlignmentFlag.AlignHCenter)
        self._layout.addStretch()

    def text(self) -> str:
        return ' '.join(text for text in (self._title.text(), self._text.text()) if text)

    def add_button(self, button: QPushButton) -> None:
        self._layout.insertSpacing(self._layout.count() - 1, SPACE_SMALL)
        self._layout.insertWidget(self._layout.count() - 1, button, 0, Qt.AlignmentFlag.AlignHCenter)

    def show_reason(self, icon: str, color_role: str, title: str, text: str, is_working: bool = False) -> None:
        set_label_icon(self._icon, icon, color_role, icon_size(ICON_OF_AN_EMPTY_LIST))
        self._title.setText(title)
        self._text.setText(text)
        self._text.setVisible(bool(text))
        self._bar.setAccessibleName(title)
        self._bar.setVisible(is_working and not prefers_reduced_motion())

    def announce_reason(self) -> None:
        "For a page that has no other line that a screen reader reads out loud."
        announce(self, self.text())
