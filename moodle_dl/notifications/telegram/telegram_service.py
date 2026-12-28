import logging

from moodle_dl.notifications.chat_formatter import utf16_length
from moodle_dl.notifications.message import Message, Room
from moodle_dl.notifications.remote_service import RemoteNotificationService
from moodle_dl.notifications.telegram.telegram_formatter import TelegramFormatter
from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter


class TelegramService(RemoteNotificationService):
    CHANNEL = 'telegram'
    REQUIRED_KEYS = ('token', 'chat_id')
    ROOM = Room(entries_in_few_courses=8, entries_in_many_courses=3, courses=8, files_per_problem=8, text_length=1500)
    # Telegram counts without the tags, so this is never too much.
    MAX_LENGTH = 4096

    def write(self, message: Message) -> list[str]:
        return TelegramFormatter().write(message, self.MAX_LENGTH, utf16_length, has_title=True)

    def deliver(self, items: list[str]) -> None:
        logging.info('Sending Notification via Telegram...')
        telegram_shooter = TelegramShooter(self.channel_config['token'], self.channel_config['chat_id'])
        self._send_each(telegram_shooter.send, items)
