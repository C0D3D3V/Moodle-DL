import logging

from moodle_dl.notifications.chat_formatter import utf16_length
from moodle_dl.notifications.discord.discord_formatter import DiscordFormatter
from moodle_dl.notifications.discord.discord_shooter import DiscordShooter
from moodle_dl.notifications.message import Message, MessageKind, Room
from moodle_dl.notifications.remote_service import RemoteNotificationService

_COLOR_OF_NEWS = 0x0F7F7B
_COLOR_OF_PROBLEM = 0xA32020


class DiscordService(RemoteNotificationService):
    CHANNEL = 'discord'
    REQUIRED_KEYS = ('webhook_urls',)
    SENDS_ERROR_REPORTS_BY_DEFAULT = False
    ROOM = Room(entries_in_few_courses=8, entries_in_many_courses=3, courses=8, files_per_problem=8, text_length=1500)
    # Of the description of an embed. All embeds of a message together have at most 6000, so each message has one.
    MAX_LENGTH = 4096

    def _check_channel_config(self, channel_config: dict) -> dict:
        channel_config = super()._check_channel_config(channel_config)
        if not channel_config:
            return {}

        webhook_urls = channel_config['webhook_urls']
        valid_urls = [url for url in webhook_urls if isinstance(url, str)] if isinstance(webhook_urls, list) else []
        if valid_urls != webhook_urls:
            logging.error('webhook_urls of discord in config.json must be a list of URLs. Other values are ignored.')
        return {**channel_config, 'webhook_urls': valid_urls} if valid_urls else {}

    def write(self, message: Message) -> list[dict]:
        formatter = DiscordFormatter()
        color = _COLOR_OF_PROBLEM if message.kind == MessageKind.PROBLEM else _COLOR_OF_NEWS
        texts = formatter.write(message, self.MAX_LENGTH, utf16_length, has_title=False)
        items = [{'embeds': [{'description': text, 'color': color}]} for text in texts] or [{}]
        items[0]['content'] = formatter.title(message)
        return items

    def deliver(self, items: list[dict]) -> None:
        logging.info('Sending Notification via Discord webhooks...')

        def send_all_to(webhook_url: str) -> None:
            self._send_each(DiscordShooter(webhook_url).send, items)

        self._send_each(send_all_to, self.channel_config['webhook_urls'], stop_if_unreachable=False)
