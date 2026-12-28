from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QCheckBox, QTextEdit, QVBoxLayout, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.gui.i18n import language_of_system
from moodle_dl.gui.theme import SPACE
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import button, field, option
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import TestMessageWorker
from moodle_dl.notifications import get_service_class


class ChannelPanel(QWidget):
    """
    The fields of one notification channel, with test, save and turn off. A subclass has the fields.

    `config_key` is the name of the channel in config.json.
    """

    config_key = ''

    def __init__(self, config: ConfigHelper, on_changed: Callable[[], None]) -> None:
        super().__init__()
        self.config = config
        self._on_changed = on_changed
        self._workers = WorkerSlot(self)
        self._labels: dict[QWidget, str] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE)
        self.fields = QVBoxLayout()
        self.fields.setSpacing(SPACE)
        layout.addLayout(self.fields)
        self.build_fields()

        buttons = FlowRow()
        self.save_btn = button(f'{self.config_key}_save', self.tr('Save'), 'save', 'primary')
        self.save_btn.clicked.connect(self._on_save)
        self.test_btn = button(f'{self.config_key}_test', self.tr('Send a test'), 'send')
        self.test_btn.clicked.connect(self._on_test)
        self.disable_btn = button(f'{self.config_key}_turn_off', self.tr('Turn off'), 'x')
        self.disable_btn.clicked.connect(self._on_turn_off)
        for channel_button in (self.save_btn, self.test_btn, self.disable_btn):
            buttons.add(channel_button)
        layout.addWidget(buttons)
        # Below the buttons, so that it does not move them away from the mouse.
        self.status = Message()
        layout.addWidget(self.status)

    def field(self, config_key: str, label: str, widget: QWidget, help_text: str = '') -> QVBoxLayout:
        self._labels[widget] = label
        return field(f'{self.config_key}_{config_key}', label, widget, help_text)

    def build_fields(self) -> None:
        raise NotImplementedError

    def show_settings(self, settings: dict) -> None:
        "Puts the saved settings into the fields. They are empty if the channel is off."
        raise NotImplementedError

    def settings(self) -> dict:
        "What is saved. The keys are those of config.json."
        raise NotImplementedError

    def fields_for_saving(self) -> list[QWidget]:
        "The fields that must not be empty."
        raise NotImplementedError

    def fields_for_a_test(self) -> list[QWidget]:
        return self.fields_for_saving()

    def load(self) -> None:
        self.status.clear()
        self.show_settings(self.config.get_notification_config(self.config_key))

    def is_on(self) -> bool:
        return bool(self.config.get_notification_config(self.config_key))

    @staticmethod
    def text_of(settings: dict, key: str) -> str:
        """The value as text, because a config edited by hand can hold a number or null."""
        value = settings.get(key)
        return '' if value is None else str(value)

    def add_error_reports_option(self) -> None:
        self.send_errors = QCheckBox(self.tr('Also send error reports'))
        self.send_errors.setObjectName(f'{self.config_key}_send_error_msg')
        self.fields.addLayout(
            option(
                self.send_errors,
                self.tr(
                    'Files that could not be downloaded, and errors that stop a run, with the reason and what you can'
                    ' do.'
                ),
            )
        )

    def show_error_reports_option(self, settings: dict) -> None:
        "On for a new channel. A saved channel shows what it does."
        service_class = get_service_class(self.config_key)
        self.send_errors.setChecked(not settings or service_class.wants_error_reports(settings))

    def _are_filled_in(self, required: list[QWidget]) -> bool:
        empty = [widget for widget in required if not self._text_in(widget)]
        if empty:
            names = ', '.join(self._labels[widget] for widget in empty)
            self.status.show_text(self.tr('Fill in first: {}').format(names), 'error')
            empty[0].setFocus()
        return not empty

    @staticmethod
    def _text_in(widget: QWidget) -> str:
        return (widget.toPlainText() if isinstance(widget, QTextEdit) else widget.text()).strip()

    def _on_save(self) -> None:
        if not self._are_filled_in(self.fields_for_saving()):
            return
        self.config.update_notification_config(self.config_key, self.settings())
        self.config.remember_system_language(language_of_system())
        self.status.show_text(self.tr('Saved. You get a message when Moodle-DL finds something new.'), 'success')
        self._on_changed()

    def _on_turn_off(self) -> None:
        self.config.remove_property(self.config_key)
        self.show_settings({})
        self.status.show_text(self.tr('This channel is off.'), 'info')
        self._on_changed()

    def _on_test(self) -> None:
        if not self._are_filled_in(self.fields_for_a_test()):
            return
        self.test_btn.setEnabled(False)
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self.status.show_text(self.tr('The test message is sent...'), 'info')
        self._workers.start(
            TestMessageWorker(self.config, self.config_key, self.settings()),
            {
                'test_successful': self._on_test_success,
                'test_failed': self._on_test_failed,
                'error_occurred': self._on_test_failed,
            },
        )

    def _on_test_success(self) -> None:
        self._end_test()
        self.status.show_text(self.tr('The test message was sent.'), 'success')

    def _on_test_failed(self, error_msg: str) -> None:
        self._end_test()
        self.status.show_text(self.tr('The test did not work: {}').format(error_msg), 'error')

    def _end_test(self) -> None:
        self.test_btn.setEnabled(True)
        self.unsetCursor()
