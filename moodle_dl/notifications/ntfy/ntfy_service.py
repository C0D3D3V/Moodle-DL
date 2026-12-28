import logging

from moodle_dl.notifications.message import Message, MessageKind, Room
from moodle_dl.notifications.ntfy.ntfy_formatter import NtfyFormatter
from moodle_dl.notifications.ntfy.ntfy_shooter import NtfyShooter
from moodle_dl.notifications.remote_service import RemoteNotificationService


class NtfyService(RemoteNotificationService):
    CHANNEL = 'ntfy'
    REQUIRED_KEYS = ('topic',)
    SENDS_ERROR_REPORTS_BY_DEFAULT = False
    ROOM = Room(
        entries_in_few_courses=5,
        entries_in_many_courses=5,
        courses=5,
        files_per_problem=3,
        text_length=500,
        counts_many_courses=True,
    )
    # The server makes an attachment out of a longer message.
    MAX_BYTES = 4096

    def write(self, message: Message) -> list[dict]:
        texts = NtfyFormatter().write(message, self.MAX_BYTES, lambda text: len(text.encode()), has_title=False)
        return [
            {
                'title': message.title,
                # ntfy writes "triggered" for an empty message.
                'message': text,
                'link': message.link,
                'is_problem': message.kind == MessageKind.PROBLEM,
            }
            for text in texts or [message.title]
        ]

    def deliver(self, items: list[dict]) -> None:
        logging.info('Sending Notification via ntfy...')
        ntfy_shooter = NtfyShooter(self.channel_config['topic'], self.channel_config.get('server'))
        self._send_each(lambda item: ntfy_shooter.send(**item), items)
