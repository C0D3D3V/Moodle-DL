import logging
import traceback
from typing import List

from moodle_dl.downloader.task import Task
from moodle_dl.notifications.notification_service import NotificationService
from moodle_dl.notifications.xmpp.xmpp_formater import XmppFormater as XF
from moodle_dl.notifications.xmpp.xmpp_shooter import XmppShooter
from moodle_dl.types import Course


class XmppService(NotificationService):
    CHANNEL = 'xmpp'
    REQUIRED_KEYS = ('sender', 'target')

    def _send_messages(self, messages: List[str]):
        """
        Sends an message
        """
        logging.info('Sending Notification via XMPP...')

        xmpp_shooter = XmppShooter(
            self.channel_config['sender'], self.channel_config.get('password', ''), self.channel_config['target']
        )
        for message_content in messages:
            try:
                xmpp_shooter.send(message_content)
            except BaseException as e:
                logging.error('While sending notification:\n%s', traceback.format_exc(), extra={'exception': e})
                raise e  # to be properly notified via Sentry

    def notify_about_changes_in_moodle(self, changes: List[Course]) -> None:
        """
        Sends out a notification about the downloaded changes.
        @param changes: A list of changed courses with changed files.
        """
        if not self.is_configured():
            return

        messages = XF.create_full_moodle_diff_messages(changes)

        self._send_messages(messages)

    def notify_about_error(self, error_description: str):
        """
        Sends out an error message if configured to do so.
        @param error_description: The error object.
        """
        if not self._sends_error_reports():
            return
        messages = XF.create_full_error_messages(error_description)

        self._send_messages(messages)

    def notify_about_failed_downloads(self, failed_downloads: List[Task]):
        """
        Sends out an message about failed download if configured to send out error messages.
        @param failed_downloads: A list of failed Tasks.
        """
        if not self._sends_error_reports():
            return
        messages = XF.create_full_failed_downloads_messages(failed_downloads)

        self._send_messages(messages)
