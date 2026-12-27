import logging
import traceback
from typing import List

from moodle_dl.downloader.task import Task
from moodle_dl.notifications.mail.mail_formater import (
    create_full_error_mail,
    create_full_failed_downloads_mail,
    create_full_moodle_diff_mail,
)
from moodle_dl.notifications.mail.mail_shooter import MailShooter
from moodle_dl.notifications.notification_service import NotificationService
from moodle_dl.types import Course


class MailService(NotificationService):
    CHANNEL = 'mail'
    REQUIRED_KEYS = ('sender', 'server_host', 'server_port', 'target')

    def _send_mail(self, subject, mail_content: (str, {str: str})):
        """
        Sends an email
        """
        try:
            logging.info('Sending Notification via Mail...')

            mail_shooter = MailShooter(
                self.channel_config['sender'],
                self.channel_config['server_host'],
                int(self.channel_config['server_port']),
                self.channel_config.get('username', ''),
                self.channel_config.get('password', ''),
            )
            mail_shooter.send(self.channel_config['target'], subject, mail_content[0], mail_content[1])
        except BaseException as e:
            logging.error('While sending notification:\n%s', traceback.format_exc(), extra={'exception': e})
            raise e  # to be properly notified via Sentry

    def notify_about_changes_in_moodle(self, changes: List[Course]) -> None:
        """
        Sends out a notification email about the downloaded changes.
        @param changes: A list of changed courses with changed files.
        """
        if not self.is_configured():
            return

        mail_content = create_full_moodle_diff_mail(changes)

        diff_count = 0
        for course in changes:
            diff_count += len(course.files)

        self._send_mail(f'{diff_count} new Changes in the Moodle courses!', mail_content)

    def notify_about_error(self, error_description: str):
        """
        Sends out an error mail if configured to do so.
        @param error_description: The error object.
        """
        if not self._sends_error_reports():
            return

        mail_content = create_full_error_mail(error_description)
        self._send_mail('Error!', mail_content)

    def notify_about_failed_downloads(self, failed_downloads: List[Task]):
        """
        Sends out an mail with all failed download if configured to send out error messages.
        @param failed_downloads: A list of failed Tasks.
        """
        if not self._sends_error_reports():
            return

        mail_content = create_full_failed_downloads_mail(failed_downloads)
        self._send_mail('Faild to download files!', mail_content)
