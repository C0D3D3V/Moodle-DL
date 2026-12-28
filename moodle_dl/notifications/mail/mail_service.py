import logging

from moodle_dl.notifications.mail.mail_formatter import PICTURE_ID, write_html, write_plain_text
from moodle_dl.notifications.mail.mail_shooter import MailShooter
from moodle_dl.notifications.message import Message, Room
from moodle_dl.notifications.remote_service import RemoteNotificationService


class MailService(RemoteNotificationService):
    CHANNEL = 'mail'
    REQUIRED_KEYS = ('sender', 'server_host', 'server_port', 'target')
    ROOM = Room(
        entries_in_few_courses=25, entries_in_many_courses=10, groups=99, files_per_problem=25, text_length=1500
    )
    # Gmail hides everything after about 102 KB.
    MAX_HTML_BYTES = 95_000

    def write(self, message: Message) -> list[tuple[str, str, str]]:
        "@return: The subject, the plain text and the HTML of one mail"
        return [(message.title, write_plain_text(message), write_html(message, self.config.get_language()))]

    def is_short_enough(self, items: list[tuple[str, str, str]]) -> bool:
        return all(len(html_text.encode()) <= self.MAX_HTML_BYTES for _subject, _plain_text, html_text in items)

    def deliver(self, items: list[tuple[str, str, str]]) -> None:
        logging.info('Sending Notification via Mail...')
        mail_shooter = MailShooter(
            self.channel_config['sender'],
            self.channel_config['server_host'],
            int(self.channel_config['server_port']),
            self.channel_config.get('username', ''),
            self.channel_config.get('password', ''),
        )
        for subject, plain_text, html_text in items:
            mail_shooter.send(self.channel_config['target'], subject, plain_text, html_text, {PICTURE_ID: 'ribbon.png'})
