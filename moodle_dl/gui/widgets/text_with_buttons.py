from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QPushButton, QVBoxLayout

from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.theme import SPACE, icon_size
from moodle_dl.gui.widgets.adaptive import FlowRow

# With less room for the texts, the buttons move below them.
_LETTERS_BESIDE_THE_BUTTONS = 38


class TextWithButtons(QFrame):
    "An icon, texts and buttons in one line, or the buttons in a second line if there is not enough room."

    def __init__(self, icon_factor: float, margins: tuple[int, int, int, int]) -> None:
        super().__init__()
        self._icon_size = icon_size(icon_factor)
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(*margins)
        self._layout.setHorizontalSpacing(SPACE)
        self._layout.setColumnStretch(1, 1)
        self._icon = QLabel()
        self._layout.addWidget(self._icon, 0, 0)
        self.texts = QVBoxLayout()
        self.texts.setSpacing(0)
        self._layout.addLayout(self.texts, 0, 1)
        self._buttons = FlowRow()
        self._are_buttons_below = False
        self._layout.addWidget(self._buttons, 0, 2)

    def add_button(self, button: QPushButton) -> None:
        self._buttons.add(button)

    def set_icon(self, icon: str, color_role: str) -> None:
        set_label_icon(self._icon, icon, color_role, self._icon_size)

    def _place_buttons(self) -> None:
        width_of_icon = 0 if self._icon.isHidden() else self._icon_size + SPACE
        room = self.width() - width_of_icon - self._buttons.width_of_one_line() - 3 * SPACE
        are_below = room < _LETTERS_BESIDE_THE_BUTTONS * self.fontMetrics().averageCharWidth()
        if are_below == self._are_buttons_below:
            return
        self._are_buttons_below = are_below
        if are_below:
            # A hidden icon leaves no column, but buttons across its column would open one.
            first_column = 1 if self._icon.isHidden() else 0
            self._layout.addWidget(self._buttons, 1, first_column, 1, 3 - first_column)
        else:
            self._layout.addWidget(self._buttons, 0, 2)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_buttons()

    def event(self, event) -> bool:
        # A button appeared, disappeared or changed its text.
        if event.type() == QEvent.Type.LayoutRequest:
            self._place_buttons()
        return super().event(event)
