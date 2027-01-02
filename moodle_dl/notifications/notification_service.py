import logging
from abc import ABCMeta, abstractmethod
from collections.abc import Callable
from typing import Any

from moodle_dl.config import ConfigHelper
from moodle_dl.config_kinds import Switch
from moodle_dl.config_schema import CHANNELS
from moodle_dl.downloader.task import Task
from moodle_dl.error_text import describe_error, describe_traceback
from moodle_dl.left_out_courses import LeftOutCourse
from moodle_dl.types import Course


class NotificationService(metaclass=ABCMeta):
    "Common class for a notification service"

    # The key of the channel in config.json, empty for a service that needs no configuration.
    CHANNEL: str = ''

    def __init__(self, config: ConfigHelper, channel_config: dict | None = None):
        "@param channel_config: Settings that are not saved yet, for a test message"
        self.config = config
        if channel_config is None and self.CHANNEL:
            channel_config = config.get_notification_config(self.CHANNEL)
        self.channel_config = self._check_channel_config(channel_config or {})

    def _check_channel_config(self, channel_config: dict) -> dict:
        "@return: Empty if the channel can not be used"
        if not channel_config:
            if self.CHANNEL:
                logging.debug('%s notifications are not configured, skipping.', self.CHANNEL)
            return {}

        if missing_keys := self._missing_keys(channel_config):
            logging.error(
                '%s in config.json is incomplete, no notifications are sent there. Missing: %s',
                self.CHANNEL,
                ', '.join(missing_keys),
            )
            return {}
        return CHANNELS[self.CHANNEL].read(channel_config).value

    @classmethod
    def _missing_keys(cls, channel_config: dict) -> list[str]:
        "With those that nobody can read, because a default could send the messages to somebody else"
        reading = CHANNELS[cls.CHANNEL].read(channel_config)
        unreadable = {wrong.path for wrong in reading.wrong_values if not wrong.is_understood}
        return [
            option.key
            for option in CHANNELS[cls.CHANNEL].options
            if (option.is_required and not reading.value.get(option.key))
            or (option.key in unreadable and not isinstance(option.kind, Switch))
        ]

    @classmethod
    def can_use(cls, channel_config: dict) -> bool:
        "Whether these settings are enough to send something."
        return bool(channel_config) and not cls._missing_keys(channel_config)

    def is_configured(self) -> bool:
        return bool(self.channel_config)

    @classmethod
    def wants_error_reports(cls, channel_config: dict) -> bool:
        return CHANNELS[cls.CHANNEL]['send_error_msg'].read_from(channel_config).value

    def sends_error_reports(self) -> bool:
        return self.is_configured() and self.wants_error_reports(self.channel_config)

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
    def notify_about_error(self, error: BaseException) -> None:
        """
        Sends out a Notification to inform about an error encountered during
        the execution of the program.
        The caller shouldn't care about if the sending was successful.
        @param error: What ended the run.
        """

    @abstractmethod
    def notify_about_failed_downloads(self, failed_downloads: list[Task]) -> None:
        """
        Sends out a Notification to inform about failed downloads encountered during
        the execution of the program.
        The caller shouldn't care about if the sending was successful.
        @param failed_downloads: A list of failed Tasks.
        """

    @abstractmethod
    def notify_about_left_out_courses(self, courses: list[LeftOutCourse]) -> None:
        "@param courses: Courses that Moodle did not give to this run"
