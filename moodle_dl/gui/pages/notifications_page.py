import logging

from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.config import ConfigHelper
from moodle_dl.config_schema import CHANNELS
from moodle_dl.gui.i18n import key_text
from moodle_dl.gui.later import call_later
from moodle_dl.gui.theme import SPACE, SPACE_BESIDE_A_PAGE, SPACE_LARGE, WIDEST_FORM, current_theme
from moodle_dl.gui.unsaved_changes import describe_loss, settle_changes, values_of_controls, words_for_leaving
from moodle_dl.gui.widgets.adaptive import Columns, FlowRow
from moodle_dl.gui.widgets.channel_list import ChannelEntry, ChannelList
from moodle_dl.gui.widgets.channel_panel import ChannelPanel
from moodle_dl.gui.widgets.forms import button, field, let_the_page_scroll_over, lines_field, option, text_label
from moodle_dl.gui.widgets.info import close_explanations
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import PageScroll, bring_into_sight
from moodle_dl.gui.widgets.save_bar import SAVE_KEY, on_changes_in
from moodle_dl.gui.widgets.switched_off_message import SwitchedOffMessage
from moodle_dl.shown_settings import ShownSettings

DEFAULT_MAIL_PORT = 587

_LETTERS_OF_A_FORM = 40


def _line(placeholder: str = '') -> QLineEdit:
    line = QLineEdit()
    line.setPlaceholderText(placeholder)
    return line


def _password_line() -> QLineEdit:
    line = QLineEdit()
    line.setEchoMode(QLineEdit.EchoMode.Password)
    return line


class TelegramPanel(ChannelPanel):
    config_key = 'telegram'

    def build_fields(self) -> None:
        self.token_input = _line('123456:ABC-DEF...')
        self.chat_id_input = _line('123456789')
        self.fields.addLayout(
            self.field(
                'token', self.tr('Bot token'), self.token_input, self.tr('You get it from @BotFather in Telegram.')
            )
        )
        self.fields.addLayout(
            self.field(
                'chat_id',
                self.tr('Chat ID'),
                self.chat_id_input,
                self.tr('Write to your bot once, then ask @userinfobot for your ID.'),
            )
        )
        self.add_error_reports_option()

    def show_settings(self, settings: dict) -> None:
        self.token_input.setText(self.text_of(settings, 'token'))
        self.chat_id_input.setText(self.text_of(settings, 'chat_id'))
        self.show_error_reports_option(settings)

    def settings(self) -> dict:
        return {
            'token': self.token_input.text().strip(),
            'chat_id': self.chat_id_input.text().strip(),
            'send_error_msg': self.send_errors.isChecked(),
        }

    def fields_for_saving(self) -> list[QWidget]:
        return [self.token_input, self.chat_id_input]


class DiscordPanel(ChannelPanel):
    config_key = 'discord'

    def build_fields(self) -> None:
        self.webhooks_input = lines_field('https://discord.com/api/webhooks/...')
        self.fields.addLayout(
            self.field(
                'webhook_urls', self.tr('Webhook addresses'), self.webhooks_input, self.tr('One address per line.')
            )
        )
        self.add_error_reports_option()

    def show_settings(self, settings: dict) -> None:
        webhook_urls = settings.get('webhook_urls')
        self.webhooks_input.setPlainText('\n'.join(map(str, webhook_urls)) if isinstance(webhook_urls, list) else '')
        self.show_error_reports_option(settings)

    def settings(self) -> dict:
        lines = self.webhooks_input.toPlainText().splitlines()
        return {
            'webhook_urls': [line.strip() for line in lines if line.strip()],
            'send_error_msg': self.send_errors.isChecked(),
        }

    def fields_for_saving(self) -> list[QWidget]:
        return [self.webhooks_input]


class MailPanel(ChannelPanel):
    config_key = 'mail'

    def build_fields(self) -> None:
        self.sender_input = _line('noreply@example.com')
        self.target_input = _line('recipient@example.com')
        self.host_input = _line('smtp.example.com')
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(DEFAULT_MAIL_PORT)
        self.username_input = _line('user@example.com')
        self.password_input = _password_line()
        self.fields.addWidget(
            Columns(
                [
                    self.field('sender', self.tr('Sender'), self.sender_input),
                    self.field('target', self.tr('Recipient'), self.target_input),
                    self.field('server_host', self.tr('Mail server (SMTP)'), self.host_input),
                    self.field('server_port', self.tr('Port (usually 587)'), self.port_spin),
                    self.field('username', self.tr('User name'), self.username_input),
                    self.field('password', self.tr('Password'), self.password_input),
                ]
            )
        )
        self.add_password_warning()
        self.add_error_reports_option()

    def show_settings(self, settings: dict) -> None:
        self.sender_input.setText(self.text_of(settings, 'sender'))
        self.host_input.setText(self.text_of(settings, 'server_host'))
        self.port_spin.setValue(self._port(settings))
        self.username_input.setText(self.text_of(settings, 'username'))
        self.password_input.setText(self.text_of(settings, 'password'))
        self.target_input.setText(self.text_of(settings, 'target'))
        self.show_error_reports_option(settings)

    @staticmethod
    def _port(settings: dict) -> int:
        """The CLI wizard saves the port as a string."""
        try:
            return int(settings.get('server_port', DEFAULT_MAIL_PORT))
        except (TypeError, ValueError):
            logging.error('server_port of mail in config.json must be a number. %d is shown.', DEFAULT_MAIL_PORT)
            return DEFAULT_MAIL_PORT

    def settings(self) -> dict:
        return {
            'sender': self.sender_input.text().strip(),
            'server_host': self.host_input.text().strip(),
            'server_port': self.port_spin.value(),
            'username': self.username_input.text().strip(),
            'password': self.password_input.text(),
            'target': self.target_input.text().strip(),
            'send_error_msg': self.send_errors.isChecked(),
        }

    def fields_for_saving(self) -> list[QWidget]:
        return [self.sender_input, self.target_input, self.host_input]

    def fields_for_a_test(self) -> list[QWidget]:
        return [*self.fields_for_saving(), self.username_input, self.password_input]


class NtfyPanel(ChannelPanel):
    config_key = 'ntfy'

    def build_fields(self) -> None:
        self.topic_input = _line('moodle-x7k2p9q4')
        self.server_input = _line(CHANNELS['ntfy'].default_of('server'))
        self.fields.addLayout(
            self.field(
                'topic',
                self.tr('Topic'),
                self.topic_input,
                self.tr('Everyone who knows the name can read along. Choose one that nobody guesses.'),
            )
        )
        self.fields.addLayout(
            self.field(
                'server', self.tr('Server'), self.server_input, self.tr('Leave it empty for the default server.')
            )
        )
        self.add_error_reports_option()

    def show_settings(self, settings: dict) -> None:
        self.topic_input.setText(self.text_of(settings, 'topic'))
        self.server_input.setText(self.text_of(settings, 'server'))
        self.show_error_reports_option(settings)

    def settings(self) -> dict:
        return {
            'topic': self.topic_input.text().strip(),
            'server': self.server_input.text().strip(),
            'send_error_msg': self.send_errors.isChecked(),
        }

    def fields_for_saving(self) -> list[QWidget]:
        return [self.topic_input]


class XmppPanel(ChannelPanel):
    config_key = 'xmpp'

    def build_fields(self) -> None:
        self.jid_input = _line('bot@jabber.example')
        self.password_input = _password_line()
        self.target_input = _line('user@jabber.example')
        self.fields.addLayout(self.field('sender', self.tr('Address of the sender (JID)'), self.jid_input))
        self.fields.addLayout(self.field('password', self.tr('Password'), self.password_input))
        self.fields.addLayout(self.field('target', self.tr('Address of the recipient (JID)'), self.target_input))
        self.add_password_warning()
        self.add_error_reports_option()

    def show_settings(self, settings: dict) -> None:
        self.jid_input.setText(self.text_of(settings, 'sender'))
        self.password_input.setText(self.text_of(settings, 'password'))
        self.target_input.setText(self.text_of(settings, 'target'))
        self.show_error_reports_option(settings)

    def settings(self) -> dict:
        return {
            'sender': self.jid_input.text().strip(),
            'password': self.password_input.text(),
            'target': self.target_input.text().strip(),
            'send_error_msg': self.send_errors.isChecked(),
        }

    def fields_for_saving(self) -> list[QWidget]:
        return [self.jid_input, self.target_input]

    def fields_for_a_test(self) -> list[QWidget]:
        return [self.jid_input, self.password_input, self.target_input]


class LengthPanel(QWidget):
    "How much the messages of all channels contain."

    def __init__(self, config: ConfigHelper) -> None:
        super().__init__()
        self.config = config
        self.title = self.tr('Length of messages')
        # What was loaded or saved last
        self._saved_values: list = []
        self._shown_settings = ShownSettings({}, {})
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE)
        layout.addWidget(text_label(self.tr('For all channels'), 'heading'))
        self.complete_lists = QCheckBox(self.tr('Name every file'))
        self.complete_lists.setObjectName('complete_lists_in_notifications')
        layout.addLayout(
            option(
                self.complete_lists,
                self.tr('A first run can then send many messages or a very long mail.'),
                more=self.tr(
                    'Without the tick, a long list ends with "and 12 more", and each run sends one message about new'
                    ' files.'
                ),
            )
        )
        self.complete_texts = QCheckBox(self.tr('Always send whole texts'))
        self.complete_texts.setObjectName('complete_texts_in_notifications')
        layout.addLayout(
            option(
                self.complete_texts,
                self.tr('Messages can get very long.'),
                more=self.tr(
                    'Without the tick, the text of a post or page comes along only if it is the only news, and a long'
                    ' text is cut.'
                ),
            )
        )
        buttons = FlowRow()
        self.save_btn = button('length_save', self.tr('Save'), 'save', 'primary')
        self.save_btn.setToolTip(key_text(SAVE_KEY))
        self.save_btn.clicked.connect(self._on_save)
        buttons.add_at_the_right(self.save_btn)
        layout.addWidget(buttons)
        self.status = Message()
        layout.addWidget(self.status)
        on_changes_in(self, self.status.clear)

    def load(self) -> None:
        self.status.clear()
        self.complete_lists.setChecked(self.config.has_complete_lists_in_notifications())
        self.complete_texts.setChecked(self.config.has_complete_texts_in_notifications())
        self._saved_values = values_of_controls(self)
        self._shown_settings = self.config.note_what_a_page_shows(self._settings())

    def _settings(self) -> dict[str, bool]:
        return {checkbox.objectName(): checkbox.isChecked() for checkbox in (self.complete_lists, self.complete_texts)}

    def discard_changes(self) -> None:
        self.load()

    def has_unsaved_changes(self) -> bool:
        return values_of_controls(self) != self._saved_values

    def describe_unsaved_changes(self, is_closing: bool) -> str:
        return describe_loss(self.title)

    def _on_save(self) -> None:
        if self.save():
            self.status.show_text(self.tr('Saved. It applies from the next message on.'), 'success')
            bring_into_sight(self.status)

    def save(self) -> bool:
        try:
            self.config.save_settings_of_a_page(self._settings(), self._shown_settings)
        except OSError as error:
            self.status.show_failed_save(error)
            bring_into_sight(self.status)
            return False
        self.load()
        return True


class NotificationsPage(QWidget):
    def __init__(self, config: ConfigHelper, opts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        # While the user is asked about the changes of the open one
        self._wanted_channel: int | None = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_BESIDE_A_PAGE, SPACE_LARGE, SPACE_BESIDE_A_PAGE, SPACE_LARGE)
        layout.setSpacing(SPACE)
        layout.addWidget(text_label(self.tr('Notifications'), 'title'))
        self.switched_off_message = SwitchedOffMessage()
        layout.addWidget(self.switched_off_message)
        layout.addWidget(
            text_label(self.tr('Moodle-DL can send you a message when it has found something new.'), 'muted')
        )
        self.damage = Message()
        layout.addWidget(self.damage)

        self.length = LengthPanel(self.config)
        self.telegram = TelegramPanel(self.tr('Telegram'), self.config, self._show_which_channels_are_on)
        self.discord = DiscordPanel(self.tr('Discord'), self.config, self._show_which_channels_are_on)
        self.mail = MailPanel(self.tr('Email'), self.config, self._show_which_channels_are_on)
        self.ntfy = NtfyPanel(self.tr('ntfy'), self.config, self._show_which_channels_are_on)
        self.xmpp = XmppPanel(self.tr('XMPP'), self.config, self._show_which_channels_are_on)
        self._channels = [
            ('send', self.telegram),
            ('message-circle', self.discord),
            ('mail', self.mail),
            ('bell', self.ntfy),
            ('hash', self.xmpp),
        ]
        list_name = self.tr('Channels and length')
        self.channel_choice = QComboBox()
        self._narrow_choice = QWidget()
        self._narrow_choice.setLayout(field('channel', list_name, self.channel_choice))
        self._narrow_choice.layout().setContentsMargins(0, 0, 0, 0)
        self._narrow_choice.hide()
        layout.addWidget(self._narrow_choice)

        columns = QHBoxLayout()
        columns.setSpacing(SPACE_LARGE)
        self.channel_list = ChannelList()
        self.channel_list.setObjectName('channels')
        self.channel_list.setAccessibleName(list_name)
        columns.addWidget(self.channel_list)
        let_the_page_scroll_over([self.channel_choice, self.mail.port_spin])
        self.tabs = QStackedWidget()
        for panel in (*(panel for _icon, panel in self._channels), self.length):
            scroll = PageScroll()
            scroll.widget().setMaximumWidth(WIDEST_FORM)
            scroll.content.addWidget(panel)
            scroll.content.addStretch()
            self.tabs.addWidget(scroll)
        columns.addWidget(self.tabs, 1)
        layout.addLayout(columns, 1)

        self._show_which_channels_are_on()
        self.channel_list.currentRowChanged.connect(self._on_channel_wanted)
        self.channel_choice.currentIndexChanged.connect(self._on_channel_wanted)
        self.tabs.currentChanged.connect(self._mark_open_channel)
        self._mark_open_channel()
        current_theme().changed.connect(self._choose_list_or_choice)
        QShortcut(QKeySequence(SAVE_KEY), self).activated.connect(lambda: self.open_panel().save_btn.click())

    def open_panel(self) -> ChannelPanel | LengthPanel:
        return [*(panel for _icon, panel in self._channels), self.length][self.tabs.currentIndex()]

    def _on_channel_wanted(self, number: int) -> None:
        if number == self.tabs.currentIndex():
            return
        if not self.has_unsaved_changes():
            self.tabs.setCurrentIndex(number)
            return
        if self._wanted_channel is None:
            # The list still handles the key or the click, and a question would stop it halfway.
            call_later(self, self._leave_channel)
        self._wanted_channel = number

    def _leave_channel(self) -> None:
        if settle_changes(self, self.open_panel(), words_for_leaving()):
            self.tabs.setCurrentIndex(self._wanted_channel)
        self._wanted_channel = None
        self._mark_open_channel()

    def _mark_open_channel(self) -> None:
        for control in (self.channel_list, self.channel_choice):
            control.blockSignals(True)
        self.channel_list.setCurrentRow(self.tabs.currentIndex())
        self.channel_choice.setCurrentIndex(self.tabs.currentIndex())
        for control in (self.channel_list, self.channel_choice):
            control.blockSignals(False)

    @property
    def save_btn(self) -> QPushButton:
        return self.open_panel().save_btn

    def has_unsaved_changes(self) -> bool:
        "Only the open channel can have some."
        return self.open_panel().has_unsaved_changes()

    def describe_unsaved_changes(self, is_closing: bool) -> str:
        return self.open_panel().describe_unsaved_changes(is_closing)

    def save(self) -> bool:
        return self.open_panel().save()

    def discard_changes(self) -> None:
        self.open_panel().discard_changes()

    def _show_which_channels_are_on(self) -> None:
        entries = [ChannelEntry(panel.title, icon, panel.state()) for icon, panel in self._channels]
        entries.append(ChannelEntry(self.length.title, 'sliders-horizontal', has_line_above=True))
        self.channel_list.set_entries(entries)
        self._show_damage()
        for number, entry in enumerate(entries):
            state = self.channel_list.state_text(entry)
            text = f'{entry.name}: {state}' if state else entry.name
            if number < self.channel_choice.count():
                self.channel_choice.setItemText(number, text)
            else:
                self.channel_choice.addItem(text)

    def _show_damage(self) -> None:
        if not self.config.has_damaged_paused_channels():
            self.damage.clear()
        elif not self.damage.text():
            text = self.tr(
                'Your paused channels cannot be read, because config.json is damaged. Repair the file, or set the'
                ' channels up again. Before Moodle-DL replaces the damaged part, it keeps a copy as config.json.broken.'
            )
            self.damage.show_text(text, 'warning', is_announced=False)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.channel_list.fit_into(self.width())
        self._choose_list_or_choice()

    def _choose_list_or_choice(self) -> None:
        "Beside the list, a form would get too narrow in a small window or with a large font."
        room_for_the_form = self.width() - self.channel_list.width() - 2 * SPACE_BESIDE_A_PAGE - SPACE_LARGE
        is_narrow = room_for_the_form < _LETTERS_OF_A_FORM * self.fontMetrics().averageCharWidth()
        if is_narrow == self._narrow_choice.isVisibleTo(self):
            return
        gone, shown = self.channel_list, self.channel_choice
        if not is_narrow:
            gone, shown = shown, gone
        had_focus = gone.hasFocus()
        self._narrow_choice.setVisible(is_narrow)
        self.channel_list.setHidden(is_narrow)
        if had_focus:
            shown.setFocus()

    def on_show(self) -> None:
        """Load current notification configuration."""
        for _icon, panel in self._channels:
            panel.load()
        self.length.load()
        close_explanations(self)
        self._show_which_channels_are_on()
