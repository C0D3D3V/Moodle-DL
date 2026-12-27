import logging
from abc import ABCMeta, abstractmethod
from typing import List, Tuple

from moodle_dl.config import ConfigHelper
from moodle_dl.downloader.task import Task
from moodle_dl.types import Course


class NotificationService(metaclass=ABCMeta):
    "Common class for a notification service"

    # The key of the channel in config.json, empty for a service that needs no configuration.
    CHANNEL: str = ''
    REQUIRED_KEYS: Tuple[str, ...] = ()

    def __init__(self, config: ConfigHelper):
        self.config = config
        self.channel_config = self._load_channel_config() if self.CHANNEL else {}

    def _load_channel_config(self) -> dict:
        channel_config = self.config.get_notification_config(self.CHANNEL)
        if not channel_config:
            logging.debug('%s notifications are not configured, skipping.', self.CHANNEL)
            return {}

        missing_keys = [key for key in self.REQUIRED_KEYS if not channel_config.get(key)]
        if missing_keys:
            logging.error(
                '%s in config.json is incomplete, no notifications are sent there. Missing: %s',
                self.CHANNEL,
                ', '.join(missing_keys),
            )
            return {}
        return channel_config

    def is_configured(self) -> bool:
        return bool(self.channel_config)

    def _sends_error_reports(self) -> bool:
        return self.is_configured() and self.channel_config.get('send_error_msg', True)

    @abstractmethod
    def notify_about_changes_in_moodle(self, changes: List[Course]) -> None:
        """
        Sends out a Notification to inform about detected changes for the
        Moodle-Account. The caller shouldn't care about if the sending was
        successful.
        @param changes: The detected changes per course.
        """

    @abstractmethod
    def notify_about_error(self, error_description: str) -> None:
        """
        Sends out a Notification to inform about an error encountered during
        the execution of the program.
        The caller shouldn't care about if the sending was successful.
        @param error_description: The error text.
        """

    @abstractmethod
    def notify_about_failed_downloads(self, failed_downloads: List[Task]) -> None:
        """
        Sends out a Notification to inform about failed downloads encountered during
        the execution of the program.
        The caller shouldn't care about if the sending was successful.
        @param failed_downloads: A list of failed Tasks.
        """
