import logging
import traceback
from typing import List

import moodle_dl.notifications.ntfy.ntfy_formatter as NF
from moodle_dl.downloader.task import Task
from moodle_dl.notifications.notification_service import NotificationService
from moodle_dl.notifications.ntfy.ntfy_shooter import NtfyShooter
from moodle_dl.types import Course


class NtfyService(NotificationService):
    CHANNEL = 'ntfy'
    REQUIRED_KEYS = ('topic',)

    def _send_messages(self, messages: List[str]):
        """
        Sends an message
        """
        logging.info("Sending Notification via ntfy...")
        ntfy_shooter = NtfyShooter(self.channel_config["topic"], self.channel_config.get("server"))

        for message in messages:
            try:
                ntfy_shooter.send(**message)
            except BaseException as e:
                logging.error(
                    "While sending notification:\n%s",
                    traceback.format_exc(),
                    extra={"exception": e},
                )
                raise e  # to be properly notified via Sentry

    def notify_about_changes_in_moodle(self, changes: List[Course]) -> None:
        """
        Sends out a notification about the downloaded changes.
        @param changes: A list of changed courses with changed files.
        """
        if not self.is_configured():
            return

        messages = NF.create_full_moodle_diff_messages(changes)

        self._send_messages(messages)

    def notify_about_error(self, error_description: str):
        """
        Sends out an error message if configured to do so.
        @param error_description: The error object.
        """

    def notify_about_failed_downloads(self, failed_downloads: List[Task]):
        """
        Sends out an message about failed download if configured to send out error messages.
        @param failed_downloads: A list of failed Tasks.
        """
