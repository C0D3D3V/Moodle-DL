from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QVBoxLayout, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.gui.theme import SPACE
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.workers import AsyncWorker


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
        self._worker: AsyncWorker | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE)
        self.fields = QVBoxLayout()
        self.fields.setSpacing(SPACE)
        layout.addLayout(self.fields)
        self.build_fields()

        self.status = Message()
        layout.addWidget(self.status)
        buttons = FlowRow()
        self.test_btn = button(self.tr('Send a test'), 'send')
        self.test_btn.clicked.connect(self._on_test)
        self.disable_btn = button(self.tr('Turn off'), 'x')
        self.disable_btn.clicked.connect(self._on_turn_off)
        self.save_btn = button(self.tr('Save'), 'save', 'primary')
        self.save_btn.clicked.connect(self._on_save)
        for name, channel_button in (('save', self.save_btn), ('test', self.test_btn), ('turn_off', self.disable_btn)):
            channel_button.setObjectName(f'{self.config_key}_{name}')
            buttons.add(channel_button)
        layout.addWidget(buttons)

    def build_fields(self) -> None:
        raise NotImplementedError

    def show_settings(self, settings: dict) -> None:
        "Puts the saved settings into the fields. They are empty if the channel is off."
        raise NotImplementedError

    def settings(self) -> dict:
        "What is saved. The keys are those of config.json."
        raise NotImplementedError

    def missing_for_saving(self) -> str:
        "The message for the user, empty if the channel can be saved."
        raise NotImplementedError

    def missing_for_a_test(self) -> str:
        return self.missing_for_saving()

    def test_worker(self) -> AsyncWorker:
        raise NotImplementedError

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

    @staticmethod
    def sends_error_reports(settings: dict) -> bool:
        """The services send error reports unless a configured channel switches them off."""
        return bool(settings) and bool(settings.get('send_error_msg', True))

    def _on_save(self) -> None:
        missing = self.missing_for_saving()
        if missing:
            self.status.show_text(missing, 'error')
            return
        self.config.update_notification_config(self.config_key, self.settings())
        self.status.show_text(self.tr('Saved. You get a message when Moodle-DL finds something new.'), 'success')
        self._on_changed()

    def _on_turn_off(self) -> None:
        self.config.remove_property(self.config_key)
        self.show_settings({})
        self.status.show_text(self.tr('This channel is off.'), 'info')
        self._on_changed()

    def _on_test(self) -> None:
        missing = self.missing_for_a_test()
        if missing:
            self.status.show_text(missing, 'error')
            return
        self.test_btn.setEnabled(False)
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self.status.show_text(self.tr('The test message is sent...'), 'info')
        self._worker = self.test_worker()
        self._worker.test_successful.connect(self._on_test_success)
        self._worker.test_failed.connect(self._on_test_failed)
        self._worker.start()

    def _on_test_success(self) -> None:
        self._end_test()
        self.status.show_text(self.tr('The test message was sent.'), 'success')

    def _on_test_failed(self, error_msg: str) -> None:
        self._end_test()
        self.status.show_text(self.tr('The test did not work: {}').format(error_msg), 'error')

    def _end_test(self) -> None:
        self.test_btn.setEnabled(True)
        self.unsetCursor()
