import logging

from moodle_dl.notifications.message import Message, Room
from moodle_dl.notifications.remote_service import RemoteNotificationService
from moodle_dl.notifications.xmpp.xmpp_formatter import XmppFormatter
from moodle_dl.notifications.xmpp.xmpp_shooter import XmppShooter


class XmppService(RemoteNotificationService):
    CHANNEL = 'xmpp'
    REQUIRED_KEYS = ('sender', 'target')
    ROOM = Room(entries_in_few_courses=8, entries_in_many_courses=3, courses=8, files_per_problem=8, text_length=1500)
    MAX_LENGTH = 4096

    def write(self, message: Message) -> list[str]:
        return XmppFormatter().write(message, self.MAX_LENGTH, len, has_title=True)

    def deliver(self, items: list[str]) -> None:
        logging.info('Sending Notification via XMPP...')
        xmpp_shooter = XmppShooter(
            self.channel_config['sender'], self.channel_config.get('password', ''), self.channel_config['target']
        )
        self._send_each(xmpp_shooter.send, items)
