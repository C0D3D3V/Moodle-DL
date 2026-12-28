from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout

from moodle_dl.gui.theme import SPACE, SPACE_SMALL, set_kind
from moodle_dl.gui.widgets.forms import ElidedCheckBox, button, option_indent, text_label


class CourseRow(QFrame):
    "A course that can be ticked, with a button for its options. A double click opens the options too."

    # The id is no int for Qt, because Moodle can send a larger number than Qt knows.
    options_requested = Signal(object, str)

    def __init__(self, course_id: int, name: str, options_text: str) -> None:
        super().__init__()
        self._course_id = course_id
        self._name = name
        self.searchable_text = f'{name} (id: {course_id})'.lower()
        set_kind(self, 'row')
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE_SMALL, 2, SPACE_SMALL, 4)
        layout.setSpacing(SPACE)

        texts = QVBoxLayout()
        texts.setSpacing(0)
        self.checkbox = ElidedCheckBox(name)
        self.checkbox.setObjectName(f'course_{course_id}')
        self.checkbox.setAccessibleDescription(f'ID {course_id}')
        texts.addWidget(self.checkbox)
        course_id_label = text_label(f'ID {course_id}', 'help')
        course_id_label.setContentsMargins(option_indent(), 0, 0, 0)
        texts.addWidget(course_id_label)
        layout.addLayout(texts, 1)

        self.options_btn = button(f'course_options_{course_id}', options_text, 'sliders-horizontal', 'flat')
        self.options_btn.setAccessibleName(f'{options_text}: {name}')
        self.options_btn.clicked.connect(self._request_options)
        layout.addWidget(self.options_btn)

    def _request_options(self) -> None:
        self.options_requested.emit(self._course_id, self._name)

    def mouseDoubleClickEvent(self, _event) -> None:
        self._request_options()
