import logging

from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLineEdit,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.config import ConfigHelper
from moodle_dl.gui.theme import SPACE, SPACE_LARGE, WIDEST_FORM
from moodle_dl.gui.widgets.adaptive import Columns, FlowRow
from moodle_dl.gui.widgets.channel_list import ChannelEntry, ChannelList
from moodle_dl.gui.widgets.channel_panel import ChannelPanel
from moodle_dl.gui.widgets.forms import button, lines_field, option, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import PageScroll

DEFAULT_MAIL_PORT = 587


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
                'chat_id', self.tr('Chat ID'), self.chat_id_input, self.tr('Send /start to @userinfobot to find it.')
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
        self.topic_input = _line('moodle_updates')
        self.server_input = _line('https://ntfy.sh/')
        self.fields.addLayout(self.field('topic', self.tr('Topic'), self.topic_input))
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
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE)
        layout.addWidget(text_label(self.tr('How long the messages are, in all channels.'), 'help'))
        self.complete_lists = QCheckBox(self.tr('Name every file'))
        self.complete_lists.setObjectName('complete_lists_in_notifications')
        layout.addLayout(
            option(
                self.complete_lists,
                self.tr(
                    'If this is off, a long list ends with "and 12 more", and each run sends one message about new'
                    ' files. If it is on, a first run can send many messages or a very long mail.'
                ),
            )
        )
        self.complete_texts = QCheckBox(self.tr('Always send whole texts'))
        self.complete_texts.setObjectName('complete_texts_in_notifications')
        layout.addLayout(
            option(
                self.complete_texts,
                self.tr(
                    'If this is off, the text of a post or page comes along only if it is the only news, and a long'
                    ' text is cut.'
                ),
            )
        )
        buttons = FlowRow()
        self.save_btn = button('length_save', self.tr('Save'), 'save', 'primary')
        self.save_btn.clicked.connect(self._on_save)
        buttons.add(self.save_btn)
        layout.addWidget(buttons)
        self.status = Message()
        layout.addWidget(self.status)

    def load(self) -> None:
        self.status.clear()
        self.complete_lists.setChecked(self.config.has_complete_lists_in_notifications())
        self.complete_texts.setChecked(self.config.has_complete_texts_in_notifications())

    def _on_save(self) -> None:
        for checkbox in (self.complete_lists, self.complete_texts):
            self.config.set_property(checkbox.objectName(), checkbox.isChecked())
        self.status.show_text(self.tr('Saved. It applies from the next message on.'), 'success')


class NotificationsPage(QWidget):
    def __init__(self, config: ConfigHelper, opts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE)
        layout.addWidget(text_label(self.tr('Notifications'), 'title'))
        layout.addWidget(
            text_label(self.tr('Moodle-DL can send you a message when it has found something new.'), 'help')
        )

        columns = QHBoxLayout()
        columns.setSpacing(SPACE_LARGE)
        self.channel_list = ChannelList()
        self.channel_list.setObjectName('channels')
        self.channel_list.setAccessibleName(self.tr('Channels and length'))
        columns.addWidget(self.channel_list)

        self.telegram = TelegramPanel(self.config, self._show_which_channels_are_on)
        self.discord = DiscordPanel(self.config, self._show_which_channels_are_on)
        self.mail = MailPanel(self.config, self._show_which_channels_are_on)
        self.ntfy = NtfyPanel(self.config, self._show_which_channels_are_on)
        self.xmpp = XmppPanel(self.config, self._show_which_channels_are_on)
        self._channels = [
            (self.tr('Telegram'), 'send', self.telegram),
            (self.tr('Discord'), 'message-circle', self.discord),
            (self.tr('Email'), 'mail', self.mail),
            (self.tr('ntfy'), 'bell', self.ntfy),
            (self.tr('XMPP'), 'hash', self.xmpp),
        ]
        self.length = LengthPanel(self.config)
        self.tabs = QStackedWidget()
        for panel in (*(panel for _name, _icon, panel in self._channels), self.length):
            scroll = PageScroll()
            scroll.widget().setMaximumWidth(WIDEST_FORM)
            scroll.content.addWidget(panel)
            scroll.content.addStretch()
            self.tabs.addWidget(scroll)
        columns.addWidget(self.tabs, 1)
        layout.addLayout(columns, 1)

        self._show_which_channels_are_on()
        self.channel_list.currentRowChanged.connect(self.tabs.setCurrentIndex)
        self.tabs.currentChanged.connect(self.channel_list.setCurrentRow)
        self.channel_list.setCurrentRow(0)

    def _show_which_channels_are_on(self) -> None:
        entries = [ChannelEntry(name, icon, panel.is_on()) for name, icon, panel in self._channels]
        self.channel_list.set_entries([*entries, ChannelEntry(self.tr('Length of messages'), 'sliders-horizontal')])

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.channel_list.fit_into(self.width())

    def on_show(self) -> None:
        """Load current notification configuration."""
        for _name, _icon, panel in self._channels:
            panel.load()
        self.length.load()
        self._show_which_channels_are_on()
