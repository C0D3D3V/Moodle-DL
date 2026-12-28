import logging

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.config import ConfigHelper
from moodle_dl.gui.icon_loader import themed_pixmap
from moodle_dl.gui.theme import SPACE, SPACE_LARGE, current_theme, icon_size
from moodle_dl.gui.widgets.adaptive import Columns
from moodle_dl.gui.widgets.channel_panel import ChannelPanel
from moodle_dl.gui.widgets.forms import PageScroll, field, text_label
from moodle_dl.gui.workers import (
    TestDiscordWorker,
    TestMailWorker,
    TestNtfyWorker,
    TestTelegramWorker,
    TestXmppWorker,
)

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
        self.send_errors = QCheckBox(self.tr('Also send error reports'))
        self.fields.addLayout(
            field(self.tr('Bot token'), self.token_input, self.tr('You get it from @BotFather in Telegram.'))
        )
        self.fields.addLayout(
            field(self.tr('Chat ID'), self.chat_id_input, self.tr('Send /start to @userinfobot to find it.'))
        )
        self.fields.addWidget(self.send_errors)

    def show_settings(self, settings: dict) -> None:
        self.token_input.setText(self.text_of(settings, 'token'))
        self.chat_id_input.setText(self.text_of(settings, 'chat_id'))
        self.send_errors.setChecked(self.sends_error_reports(settings))

    def settings(self) -> dict:
        return {
            'token': self.token_input.text().strip(),
            'chat_id': self.chat_id_input.text().strip(),
            'send_error_msg': self.send_errors.isChecked(),
        }

    def missing_for_saving(self) -> str:
        settings = self.settings()
        return '' if settings['token'] and settings['chat_id'] else self.tr('Enter the bot token and the chat ID.')

    def test_worker(self) -> TestTelegramWorker:
        settings = self.settings()
        return TestTelegramWorker(settings['token'], settings['chat_id'])


class DiscordPanel(ChannelPanel):
    config_key = 'discord'

    def build_fields(self) -> None:
        self.webhooks_input = QTextEdit()
        self.webhooks_input.setPlaceholderText('https://discord.com/api/webhooks/...')
        self.webhooks_input.setAcceptRichText(False)
        # Otherwise the keyboard can not leave the field.
        self.webhooks_input.setTabChangesFocus(True)
        self.webhooks_input.setFixedHeight(5 * self.fontMetrics().lineSpacing() + 2 * SPACE)
        self.fields.addLayout(
            field(self.tr('Webhook addresses'), self.webhooks_input, self.tr('One address per line.'))
        )

    def show_settings(self, settings: dict) -> None:
        webhook_urls = settings.get('webhook_urls')
        self.webhooks_input.setPlainText('\n'.join(map(str, webhook_urls)) if isinstance(webhook_urls, list) else '')

    def settings(self) -> dict:
        lines = self.webhooks_input.toPlainText().splitlines()
        return {'webhook_urls': [line.strip() for line in lines if line.strip()]}

    def missing_for_saving(self) -> str:
        return '' if self.settings()['webhook_urls'] else self.tr('Enter at least one webhook address.')

    def test_worker(self) -> TestDiscordWorker:
        return TestDiscordWorker(self.settings()['webhook_urls'])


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
        self.send_errors = QCheckBox(self.tr('Also send error reports'))
        self.fields.addWidget(
            Columns(
                [
                    field(self.tr('Sender'), self.sender_input),
                    field(self.tr('Recipient'), self.target_input),
                    field(self.tr('Mail server (SMTP)'), self.host_input),
                    field(self.tr('Port (mostly 587)'), self.port_spin),
                    field(self.tr('User name'), self.username_input),
                    field(self.tr('Password'), self.password_input),
                ]
            )
        )
        self.fields.addWidget(self.send_errors)

    def show_settings(self, settings: dict) -> None:
        self.sender_input.setText(self.text_of(settings, 'sender'))
        self.host_input.setText(self.text_of(settings, 'server_host'))
        self.port_spin.setValue(self._port(settings))
        self.username_input.setText(self.text_of(settings, 'username'))
        self.password_input.setText(self.text_of(settings, 'password'))
        self.target_input.setText(self.text_of(settings, 'target'))
        self.send_errors.setChecked(self.sends_error_reports(settings))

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

    def missing_for_saving(self) -> str:
        settings = self.settings()
        if settings['sender'] and settings['server_host'] and settings['target']:
            return ''
        return self.tr('Enter the sender, the recipient and the mail server.')

    def missing_for_a_test(self) -> str:
        settings = self.settings()
        if settings['username'] and settings['password']:
            return self.missing_for_saving()
        return self.tr('Fill in all fields for a test.')

    def test_worker(self) -> TestMailWorker:
        settings = self.settings()
        return TestMailWorker(
            settings['sender'],
            settings['server_host'],
            settings['server_port'],
            settings['username'],
            settings['password'],
            settings['target'],
        )


class NtfyPanel(ChannelPanel):
    config_key = 'ntfy'

    def build_fields(self) -> None:
        self.topic_input = _line('moodle_updates')
        self.server_input = _line('https://ntfy.sh/')
        self.fields.addLayout(field(self.tr('Topic'), self.topic_input))
        self.fields.addLayout(
            field(self.tr('Server'), self.server_input, self.tr('Leave it empty for the default server.'))
        )

    def show_settings(self, settings: dict) -> None:
        self.topic_input.setText(self.text_of(settings, 'topic'))
        self.server_input.setText(self.text_of(settings, 'server'))

    def settings(self) -> dict:
        return {'topic': self.topic_input.text().strip(), 'server': self.server_input.text().strip()}

    def missing_for_saving(self) -> str:
        return '' if self.settings()['topic'] else self.tr('Enter a topic.')

    def test_worker(self) -> TestNtfyWorker:
        settings = self.settings()
        return TestNtfyWorker(settings['topic'], settings['server'])


class XmppPanel(ChannelPanel):
    config_key = 'xmpp'

    def build_fields(self) -> None:
        self.jid_input = _line('bot@jabber.example')
        self.password_input = _password_line()
        self.target_input = _line('user@jabber.example')
        self.send_errors = QCheckBox(self.tr('Also send error reports'))
        self.fields.addLayout(field(self.tr('Address of the sender (JID)'), self.jid_input))
        self.fields.addLayout(field(self.tr('Password'), self.password_input))
        self.fields.addLayout(field(self.tr('Address of the recipient (JID)'), self.target_input))
        self.fields.addWidget(self.send_errors)

    def show_settings(self, settings: dict) -> None:
        self.jid_input.setText(self.text_of(settings, 'sender'))
        self.password_input.setText(self.text_of(settings, 'password'))
        self.target_input.setText(self.text_of(settings, 'target'))
        self.send_errors.setChecked(self.sends_error_reports(settings))

    def settings(self) -> dict:
        return {
            'sender': self.jid_input.text().strip(),
            'password': self.password_input.text(),
            'target': self.target_input.text().strip(),
            'send_error_msg': self.send_errors.isChecked(),
        }

    def missing_for_saving(self) -> str:
        settings = self.settings()
        return '' if settings['sender'] and settings['target'] else self.tr('Enter both addresses.')

    def missing_for_a_test(self) -> str:
        return self.missing_for_saving() if self.settings()['password'] else self.tr('Fill in all fields for a test.')

    def test_worker(self) -> TestXmppWorker:
        settings = self.settings()
        return TestXmppWorker(settings['sender'], settings['password'], settings['target'])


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
        columns.setSpacing(SPACE)
        self.channel_list = QListWidget()
        self.channel_list.setObjectName('channels')
        self.channel_list.setAccessibleName(self.tr('Channels'))
        self.channel_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        columns.addWidget(self.channel_list)

        self.telegram = TelegramPanel(self.config, self._show_which_channels_are_on)
        self.discord = DiscordPanel(self.config, self._show_which_channels_are_on)
        self.mail = MailPanel(self.config, self._show_which_channels_are_on)
        self.ntfy = NtfyPanel(self.config, self._show_which_channels_are_on)
        self.xmpp = XmppPanel(self.config, self._show_which_channels_are_on)
        self._channels = [
            (self.tr('Telegram'), self.telegram),
            (self.tr('Discord'), self.discord),
            (self.tr('Email'), self.mail),
            (self.tr('ntfy'), self.ntfy),
            (self.tr('XMPP'), self.xmpp),
        ]
        self.tabs = QStackedWidget()
        for _name, panel in self._channels:
            scroll = PageScroll()
            scroll.content.addWidget(panel)
            scroll.content.addStretch()
            self.tabs.addWidget(scroll)
            self.channel_list.addItem(QListWidgetItem())
        columns.addWidget(self.tabs, 1)
        layout.addLayout(columns, 1)

        self._show_which_channels_are_on()
        self.channel_list.currentRowChanged.connect(self.tabs.setCurrentIndex)
        self.tabs.currentChanged.connect(self.channel_list.setCurrentRow)
        self.channel_list.setCurrentRow(0)
        current_theme().changed.connect(self._show_which_channels_are_on)

    def _show_which_channels_are_on(self) -> None:
        for row, (name, panel) in enumerate(self._channels):
            state = self.tr('on') if panel.is_on() else self.tr('off')
            item = self.channel_list.item(row)
            item.setText(f'{name}: {state}')
            icon = 'circle-check' if panel.is_on() else 'minus'
            item.setIcon(QIcon(themed_pixmap(icon, 'success' if panel.is_on() else 'muted', 2 * icon_size())))
        self.channel_list.setIconSize(QSize(icon_size(), icon_size()))
        self.channel_list.setFixedWidth(
            self.channel_list.sizeHintForColumn(0) + 2 * self.channel_list.frameWidth() + SPACE
        )

    def on_show(self) -> None:
        """Load current notification configuration."""
        for _name, panel in self._channels:
            panel.load()
        self._show_which_channels_are_on()
