import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from moodle_dl.config_file import ConfigInUseError, DamagedConfigError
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

    def show_failed_save(self, error: OSError, consequence: str = '') -> None:
        """
        For settings that could not be written. After a damaged config.json was named here, the next save replaces it.
        @param consequence: A sentence about what that means here
        """
        details = ''
        if isinstance(error, DamagedConfigError):
            advice = self.tr(
                'This could not be saved, because the file with your settings (config.json) is damaged. If you changed'
                ' it yourself, correct it. Otherwise try it once more: Moodle-DL then writes it anew and keeps the'
                ' damaged one as a copy. Options with a warning are off after that.'
            )
            details = error.reason
            error.is_known_to_the_user = True
        elif isinstance(error, ConfigInUseError):
            advice = self.tr(
                'This could not be saved, because Moodle-DL is also saving somewhere else. Try it once more in a'
                ' moment. If that does not help, close Moodle-DL there or restart the computer.'
            )
            logging.warning('config.json could not be saved: %s', describe_error(error))
        else:
            advice = self.tr(
                'This could not be saved. Check that the disk is not full and that config.json can be changed.'
            )
            details = describe_error(error)
        self.show_text(f'{consequence} {advice}\n{details}'.strip(), 'error')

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
