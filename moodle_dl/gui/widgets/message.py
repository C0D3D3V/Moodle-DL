from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from moodle_dl.error_text import describe_error
from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.theme import SPACE, SPACE_MEDIUM, set_kind
from moodle_dl.gui.widgets.adaptive import FlowRow, TextLabel

_ICONS = {'info': 'info', 'success': 'circle-check', 'warning': 'triangle-alert', 'error': 'circle-alert'}


class Message(QFrame):
    "A line on the page that says what happened. Hidden while it has no text."

    text_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None, is_as_wide_as_its_text: bool = False) -> None:
        super().__init__(parent)
        self._is_as_wide_as_its_text = is_as_wide_as_its_text
        self.level = 'info'
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE, SPACE_MEDIUM, SPACE, SPACE_MEDIUM)
        layout.setSpacing(SPACE_MEDIUM)
        self._icon = QLabel()
        layout.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignTop)
        self._label = TextLabel()
        self._label.make_selectable()
        self._column = QVBoxLayout()
        self._column.setSpacing(SPACE_MEDIUM)
        self._column.addWidget(self._label)
        layout.addLayout(self._column, 1)
        self._buttons: FlowRow | None = None
        self.hide()

    def add_button(self, button: QPushButton) -> None:
        "It stands below the text."
        if self._buttons is None:
            self._buttons = FlowRow()
            self._column.addWidget(self._buttons)
        self._buttons.add(button)

    def text(self) -> str:
        return self._label.text()

    def show_text(self, text: str, level: str = 'info', is_announced: bool = True) -> None:
        "`level` is one of `theme.LEVELS`."
        self.level = level
        self._label.setText(text)
        set_label_icon(self._icon, _ICONS[level], level)
        set_kind(self, f'message {level}')
        self.setAccessibleName(text)
        if self._is_as_wide_as_its_text:
            self._limit_width()
        self.setVisible(bool(text))
        if is_announced:
            announce(self, text)
        self.text_changed.emit(text)

    def show_failed_save(self, error: OSError | str) -> None:
        "For a file with settings that could not be written. A text is an error that is described already."
        advice = self.tr(
            'This could not be saved. Check that the disk is not full and that config.json can be changed.'
        )
        self.show_text(f'{advice}\n{error if isinstance(error, str) else describe_error(error)}', 'error')

    def _limit_width(self) -> None:
        self.ensurePolished()
        metrics = self._label.fontMetrics()
        widest_line = max(metrics.horizontalAdvance(line) for line in self.text().split('\n'))
        self.setMaximumWidth(widest_line + self._icon.width() + 2 * SPACE + 2 * SPACE_MEDIUM)

    def clear(self) -> None:
        self._label.clear()
        self.setAccessibleName('')
        self.hide()
        self.text_changed.emit('')
