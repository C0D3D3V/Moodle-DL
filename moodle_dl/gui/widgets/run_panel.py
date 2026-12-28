from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.theme import ICON_OF_A_STATE, SPACE, icon_size, set_kind
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import text_label

# With less room for the texts, the buttons move below them.
_LETTERS_BESIDE_THE_BUTTONS = 38


class TextWithButtons(QFrame):
    "An icon, texts and buttons in one line, or the buttons in a second line if there is not enough room."

    def __init__(self, icon_factor: float) -> None:
        super().__init__()
        self._icon_size = icon_size(icon_factor)
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(SPACE, SPACE, SPACE, SPACE)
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
        room = self.width() - self._icon_size - self._buttons.width_of_one_line() - 4 * SPACE
        are_below = room < _LETTERS_BESIDE_THE_BUTTONS * self.fontMetrics().averageCharWidth()
        if are_below == self._are_buttons_below:
            return
        self._are_buttons_below = are_below
        if are_below:
            self._layout.addWidget(self._buttons, 1, 0, 1, 3)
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


class RunPanel(TextWithButtons):
    "What the run does now, how far it is, and what the user can do next."

    def __init__(self) -> None:
        super().__init__(ICON_OF_A_STATE)
        set_kind(self, 'card')
        # Holds the focus while no button can take it, and shows that with its border.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.headline = text_label('', 'headline')
        self.details = text_label('')
        self.texts.addWidget(self.headline)
        self.texts.addWidget(self.details)
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self._layout.addWidget(self.progress_bar, 2, 0, 1, 3)

    def show_state(self, icon: str, color_role: str, headline: str, details: str) -> None:
        self.set_icon(icon, color_role)
        self.headline.setText(headline)
        self.details.setText(details)
        self.setAccessibleName(headline)
        self.setAccessibleDescription(details)
        self.progress_bar.setAccessibleName(headline)
        set_kind(self.progress_bar, color_role)
