from PySide6.QtCore import Qt
from PySide6.QtWidgets import QProgressBar

from moodle_dl.gui.theme import ICON_OF_A_STATE, SPACE, set_kind
from moodle_dl.gui.widgets.forms import text_label
from moodle_dl.gui.widgets.text_with_buttons import TextWithButtons


class RunPanel(TextWithButtons):
    "What the run does now, how far it is, and what the user can do next."

    def __init__(self) -> None:
        super().__init__(ICON_OF_A_STATE, (SPACE + 4, SPACE, SPACE + 4, SPACE))
        self._layout.setVerticalSpacing(SPACE)
        set_kind(self, 'card')
        # Holds the focus while no button can take it, and shows that with its border.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.headline = text_label('', 'headline')
        self.details = text_label('', 'muted')
        self.texts.addWidget(self.headline)
        self.texts.addWidget(self.details)
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self._layout.addWidget(self.progress_bar, 2, 0, 1, 3)

    def show_state(self, icon: str, color_role: str, headline: str, details: str) -> None:
        self.set_icon(icon, color_role)
        self.headline.setText(headline)
        self.show_details(details)
        self.setAccessibleName(headline)
        self.progress_bar.setAccessibleName(headline)
        set_kind(self.progress_bar, color_role)

    def show_details(self, details: str) -> None:
        self.details.setText(details)
        self.setAccessibleDescription(details)
