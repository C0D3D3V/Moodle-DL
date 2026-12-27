import logging
from typing import List

from moodle_dl.downloader.task import Task
from moodle_dl.notifications.discord.discord_formatter import DiscordFormatter as DF
from moodle_dl.notifications.discord.discord_shooter import DiscordShooter
from moodle_dl.notifications.notification_service import NotificationService
from moodle_dl.types import Course


class DiscordService(NotificationService):
    CHANNEL = 'discord'
    REQUIRED_KEYS = ('webhook_urls',)

    def _load_channel_config(self) -> dict:
        channel_config = super()._load_channel_config()
        webhook_urls = channel_config.get('webhook_urls', [])
        if not isinstance(webhook_urls, list) or not all(isinstance(url, str) for url in webhook_urls):
            logging.error('webhook_urls of discord in config.json must be a list of URLs. Nothing is sent there.')
            return {}
        return channel_config

    def _send_embeds(self, embeds: []):
        """
        Sends a Discord webhook notification
        """
        logging.info('Sending Notification via Discord webhooks...')

        self._send_each(
            lambda webhook_url: DiscordShooter([webhook_url]).send(embeds),
            self.channel_config['webhook_urls'],
            stop_if_unreachable=False,
        )

    def notify_about_changes_in_moodle(self, changes: [Course]) -> None:
        """
        Sends out a notification about the downloaded changes.
        @param changes: A list of changed courses with changed files.
        """
        if not self.is_configured():
            return

        messages = DF.create_full_moodle_diff_messages(changes, self.config.get_moodle_URL().url_base)

        self._send_embeds(messages)

    def notify_about_error(self, error_description: str) -> None:
        # Not yet implemented
        pass

    def notify_about_failed_downloads(self, failed_downloads: List[Task]) -> None:
        # Not yet implemented
        pass
