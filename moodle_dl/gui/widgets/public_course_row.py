from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.theme import SPACE_SMALL, set_kind
from moodle_dl.gui.widgets.forms import text_label
from moodle_dl.gui.widgets.text_with_buttons import TextWithButtons


class PublicCourseRow(TextWithButtons):
    "A course without a box: its name, what is known about it, its state, and buttons."

    def __init__(self, course_id: int, name: str, details: str) -> None:
        super().__init__(1, (SPACE_SMALL, 4, SPACE_SMALL, 4))
        self._icon.hide()
        set_kind(self, 'row')
        self.course_id = course_id
        self.name = name
        self.details = details
        self.searchable_text = f'{name} (id: {course_id})'.lower()
        self.texts.addWidget(text_label(name))
        self.texts.addWidget(text_label(details, 'help'))
        # Hidden as a whole. With an empty layout in its place, Qt gives the texts hardly any width.
        self._state = QWidget()
        state = QHBoxLayout(self._state)
        state.setContentsMargins(0, 0, 0, 0)
        state.setSpacing(SPACE_SMALL)
        self._state_icon = QLabel()
        state.addWidget(self._state_icon, 0, Qt.AlignmentFlag.AlignTop)
        self.state_label = text_label('', 'help')
        state.addWidget(self.state_label, 1)
        self._state.hide()
        self.texts.addWidget(self._state)

    def show_state(self, icon: str, color_role: str, text: str) -> None:
        self.state_label.setText(text)
        self._state.setVisible(bool(text))
        if text:
            set_label_icon(self._state_icon, icon, color_role)

    def describe(self) -> str:
        "For a button whose name has the name of the course already"
        return '. '.join(text for text in (self.details, self.state_label.text().rstrip('.')) if text)

    def name_button(self, button: QPushButton) -> None:
        button.setAccessibleName(f'{button.text()}: {self.name}')
        button.setAccessibleDescription(self.describe())
