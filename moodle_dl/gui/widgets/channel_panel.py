from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QAbstractSpinBox, QCheckBox, QLineEdit, QTextEdit, QVBoxLayout, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.gui.dialogs.confirm import confirm
from moodle_dl.gui.i18n import key_text, language_of_system
from moodle_dl.gui.icon_loader import set_icon
from moodle_dl.gui.theme import SPACE
from moodle_dl.gui.unsaved_changes import describe_loss
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import button, field, option, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import bring_into_sight
from moodle_dl.gui.widgets.save_bar import SAVE_KEY, on_changes_in
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import TestMessageWorker
from moodle_dl.notifications import ChannelState, get_channel_state, get_service_class
from moodle_dl.shown_settings import ShownSettings


class ChannelPanel(QWidget):
    """
    The fields of one notification channel, with test, pause, save and delete. A subclass has the fields.

    `title` is the name of the channel for the user, `config_key` its name in config.json.
    """

    config_key = ''

    def __init__(self, title: str, config: ConfigHelper, on_changed: Callable[[], None]) -> None:
        super().__init__()
        self.title = title
        self.config = config
        self._on_changed = on_changed
        self._workers = WorkerSlot(self)
        self._labels: dict[QWidget, str] = {}
        # What the fields contained when they were loaded or saved
        self._shown_settings = ShownSettings({}, {})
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
        # One button for both ways, so that it stays in its place and keeps the focus.
        self.pause_btn = button(f'{self.config_key}_pause', self.tr('Pause'), 'circle-pause')
        self.pause_btn.clicked.connect(self._on_pause_or_turn_on)
        self.save_btn.setToolTip(key_text(SAVE_KEY))
        buttons.add(self.test_btn)
        buttons.add(self.pause_btn)
        buttons.add_at_the_right(self.save_btn)
        layout.addWidget(buttons)
        # In a line of its own, so that nobody hits it in place of another one.
        self.delete_btn = button(f'{self.config_key}_delete', self.tr('Delete data...'), 'trash-2', 'danger')
        self.delete_btn.setAccessibleDescription(self.tr('Asks before it deletes.'))
        self.delete_btn.clicked.connect(self._on_delete)
        layout.addWidget(self.delete_btn, 0, Qt.AlignmentFlag.AlignLeft)
        # Below the buttons, so that it does not move them away from the mouse.
        self.status = Message()
        layout.addWidget(self.status)
        on_changes_in(self, self._forget_the_last_result)

    def field(self, config_key: str, label: str, widget: QWidget, help_text: str = '') -> QVBoxLayout:
        self._labels[widget] = label
        return field(f'{self.config_key}_{config_key}', label, widget, help_text)

    def build_fields(self) -> None:
        raise NotImplementedError

    def show_settings(self, settings: dict) -> None:
        "Puts the saved settings into the fields. They are empty if nothing is saved."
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
        self._show_saved_settings()
        self._show_state()
        self._show_what_always_counts()

    def _show_saved_settings(self) -> None:
        saved = self.config.get_saved_notification_config(self.config_key)
        self.show_settings(saved)
        self._shown_settings = ShownSettings(self.settings(), saved)

    def discard_changes(self) -> None:
        self.load()

    def has_unsaved_changes(self) -> bool:
        return self.settings() != self._shown_settings.values

    def describe_unsaved_changes(self, is_closing: bool) -> str:
        text = describe_loss(self.title)
        if self.state() == ChannelState.OFF:
            text += ' ' + self.tr('Saving turns {} on.').format(self.title)
        return text

    def _show_what_always_counts(self) -> None:
        if self.state() == ChannelState.PAUSED:
            self.status.show_text(self._text_of_a_pause(), 'info', is_announced=False)
        else:
            self.status.clear()

    def _forget_the_last_result(self) -> None:
        "It does not fit any more to what the fields contain now."
        is_test_running = not self.test_btn.isEnabled()
        if not is_test_running:
            self._show_what_always_counts()

    def state(self) -> ChannelState:
        return get_channel_state(self.config, self.config_key)

    def _show_state(self) -> None:
        is_paused = self.state() == ChannelState.PAUSED
        self.pause_btn.setText(self.tr('Turn on') if is_paused else self.tr('Pause'))
        self.pause_btn.setAccessibleDescription(
            self.tr('Starts the messages again.')
            if is_paused
            else self.tr('Stops the messages. What you filled in stays.')
        )
        set_icon(self.pause_btn, 'bell' if is_paused else 'circle-pause')
        self.pause_btn.setHidden(self.state() == ChannelState.OFF)
        self.delete_btn.setVisible(bool(self.config.get_saved_notification_config(self.config_key)))

    def _text_of_a_pause(self) -> str:
        return self.tr('{} is paused. It sends no messages and no error reports. What you filled in stays.').format(
            self.title
        )

    @staticmethod
    def text_of(settings: dict, key: str) -> str:
        """The value as text, because a config edited by hand can hold a number or null."""
        value = settings.get(key)
        return '' if value is None else str(value)

    def add_password_warning(self) -> None:
        warning = self.tr(
            'The password is saved as plain text in config.json. Use an account that you need for nothing else.'
        )
        self.password_input.setAccessibleDescription(warning)
        self.fields.addWidget(text_label(warning, 'help'))

    def add_error_reports_option(self) -> None:
        self.send_errors = QCheckBox(self.tr('Also send error reports'))
        self.send_errors.setObjectName(f'{self.config_key}_send_error_msg')
        self.fields.addLayout(
            option(
                self.send_errors,
                self.tr('Failed files, courses that are left out, and errors that stop a run.'),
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
            bring_into_sight(self.status, focused=empty[0])
        return not empty

    @staticmethod
    def _text_in(widget: QWidget) -> str:
        return (widget.toPlainText() if isinstance(widget, QTextEdit) else widget.text()).strip()

    def save(self) -> bool:
        if not self._are_filled_in(self.fields_for_saving()) or not self._is_written(self._save_settings):
            return False
        self.config.remember_system_language(language_of_system())
        saved = self.config.get_saved_notification_config(self.config_key)
        if {**saved, **self.settings()} == saved:
            self._shown_settings = ShownSettings(self.settings(), saved)
        else:
            # Another program has changed what the user left alone.
            self._show_saved_settings()
        self._show_state()
        self._show_what_always_counts()
        self._on_changed()
        return True

    def _on_save(self) -> None:
        if not self.save():
            return
        if self.state() == ChannelState.OFF:
            text, level = self.tr('Deleted. {} is off.'), 'info'
        elif self.state() == ChannelState.PAUSED:
            text, level = self.tr('Saved. {} stays paused. Press Turn on to get messages.'), 'info'
        else:
            text, level = self.tr('Saved. {} is on. You get a message when Moodle-DL finds something new.'), 'success'
        self._report(text.format(self.title), level)

    def _save_settings(self) -> None:
        with self.config.in_one_write():
            settings = self.settings()
            login = settings.keys() - {'send_error_msg'}
            if saved := self.config.get_saved_notification_config(self.config_key):
                settings = self._shown_settings.leave_out_changes_of_others(settings, saved, belonging_together=login)
            elif self._shown_settings.saved and not any(
                self._shown_settings.is_changed_by_the_user(key, settings) for key in login
            ):
                # Another program has deleted the channel. Only a login that the user typed turns it on again.
                return
            if self.state() == ChannelState.OFF:
                # Incomplete settings can stand among the paused ones, and saving turns a channel on that was off.
                self.config.resume_notifications(self.config_key)
            self.config.update_notification_config(self.config_key, settings)

    def _is_written(self, change: Callable[[], None]) -> bool:
        "Changes the config. If the file can not be written, nothing changes and the page says so."
        try:
            change()
        except OSError as error:
            self.status.show_failed_save(error)
            bring_into_sight(self.status)
            return False
        return True

    def _report(self, text: str, level: str) -> None:
        "After every change of the state."
        self._show_state()
        self.status.show_text(text, level)
        self._on_changed()
        bring_into_sight(self.status)

    def _on_pause_or_turn_on(self) -> None:
        if self.state() == ChannelState.PAUSED:
            if not self._is_written(lambda: self.config.resume_notifications(self.config_key)):
                return
            text = self.tr('{} is on again. What was new during the pause is not sent later.').format(self.title)
            level = 'success'
        else:
            if not self._is_written(lambda: self.config.pause_notifications(self.config_key)):
                return
            text, level = self._text_of_a_pause(), 'info'
        if self.has_unsaved_changes():
            text += ' ' + self.tr('Your changes are not saved yet.')
        self._report(text, level)

    def _on_delete(self) -> None:
        question = self.tr(
            'Everything that is saved for this channel is deleted, and it sends no more messages. You cannot undo this.'
        )
        if self.state() == ChannelState.ON:
            question += ' ' + self.tr('To stop the messages only for a while, use Pause.')
        if not confirm(
            self,
            self.tr('Delete the data of {}?').format(self.title),
            question,
            action=self.tr('Delete'),
            keep=self.tr('Keep'),
            icon='trash-2',
            is_dangerous=True,
        ):
            return
        if not self._is_written(lambda: self.config.delete_notification_config(self.config_key)):
            return
        self._show_saved_settings()
        self.fields_for_a_test()[0].setFocus()
        self._report(self.tr('Deleted. {} is off.').format(self.title), 'info')

    def _on_test(self) -> None:
        if not self._are_filled_in(self.fields_for_a_test()):
            return
        self.test_btn.setEnabled(False)
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self.status.show_text(self.tr('The test message is sent...'), 'info')
        bring_into_sight(self.status)
        self._workers.start(
            TestMessageWorker(self.config, self.config_key, self.settings()),
            {
                'test_successful': self._on_test_success,
                'test_failed': self._on_test_failed,
                'error_occurred': self._on_test_failed,
            },
        )

    def _on_test_success(self) -> None:
        self._show_result_of_the_test(self.tr('The test message was sent.'), 'success')

    def _on_test_failed(self, error_msg: str) -> None:
        self._show_result_of_the_test(self.tr('The test did not work: {}').format(error_msg), 'error')

    def _show_result_of_the_test(self, text: str, level: str) -> None:
        self._end_test()
        if self.state() == ChannelState.PAUSED:
            text += '\n' + self.tr('{} stays paused.').format(self.title)
        self.status.show_text(text, level)
        # Who types in a field meanwhile keeps it in sight.
        if not isinstance(self.window().focusWidget(), (QAbstractSpinBox, QLineEdit, QTextEdit)):
            bring_into_sight(self.status)

    def _end_test(self) -> None:
        self.test_btn.setEnabled(True)
        self.unsetCursor()
