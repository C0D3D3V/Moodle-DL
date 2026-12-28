import logging
from abc import ABCMeta, abstractmethod
from collections.abc import Callable
from typing import Any

from moodle_dl.config import ConfigHelper
from moodle_dl.downloader.task import Task
from moodle_dl.error_text import describe_error, describe_traceback
from moodle_dl.types import Course


class NotificationService(metaclass=ABCMeta):
    "Common class for a notification service"

    # The key of the channel in config.json, empty for a service that needs no configuration.
    CHANNEL: str = ''
    REQUIRED_KEYS: tuple[str, ...] = ()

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

    def report_failure(self, error: Exception) -> None:
        logging.error('%s failed: %s', type(self).__name__, describe_error(error), extra={'exception': error})
        logging.debug(describe_traceback(error))

    def _send_each(self, send: Callable[[Any], None], items: list[Any], stop_if_unreachable: bool = True) -> None:
        """
        Call send for every item. Raise an error only if nothing was delivered, because the caller sends
        everything again after an error.
        @param stop_if_unreachable: Do not wait for the timeout again, if all items go to the same server
        """
        errors = []
        delivered = 0
        for item in items:
            try:
                send(item)
                delivered += 1
            except Exception as error:
                errors.append(error)
                if stop_if_unreachable and isinstance(error, ConnectionError):
                    break

        if errors and not delivered:
            raise errors[0]
        for error in errors:
            self.report_failure(error)
        if errors:
            logging.error(
                '%s: %d of %d messages were not delivered and are not sent again.',
                type(self).__name__,
                len(items) - delivered,
                len(items),
            )

    @abstractmethod
    def notify_about_changes_in_moodle(self, changes: list[Course]) -> None:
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
    def notify_about_failed_downloads(self, failed_downloads: list[Task]) -> None:
        """
        Sends out a Notification to inform about failed downloads encountered during
        the execution of the program.
        The caller shouldn't care about if the sending was successful.
        @param failed_downloads: A list of failed Tasks.
        """
