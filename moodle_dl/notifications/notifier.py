"""Send to all notification channels. A channel that fails is reported and never stops the others."""

import logging
from collections.abc import Callable

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.task import Task
from moodle_dl.failures import PostSyncCommandError
from moodle_dl.left_out_courses import LeftOutCourse
from moodle_dl.notifications.notification_service import NotificationService
from moodle_dl.types import Course


def notify_about_pending_changes(services: list[NotificationService], database: StateRecorder) -> list[Course]:
    """
    Send the changes that were not sent yet and return them.
    If every configured remote channel fails, the changes stay pending for the next run.
    """
    changes = database.changes_to_notify()
    if not changes:
        return []

    failed = _notify_each(services, lambda service: service.notify_about_changes_in_moodle(changes))
    remote = [service for service in services if service.CHANNEL and service.is_configured()]
    if remote and all(service in failed for service in remote):
        logging.warning('No notification channel could be reached. The changes are sent again on the next run.')
    else:
        database.notified(changes)
    return changes


def notify_about_failed_downloads(services: list[NotificationService], failed_downloads: list[Task]) -> None:
    if failed_downloads:
        _notify_each(services, lambda service: service.notify_about_failed_downloads(failed_downloads))


def notify_about_error(services: list[NotificationService], error: BaseException) -> None:
    _notify_each(services, lambda service: service.notify_about_error(error))


def notify_about_failed_command(services: list[NotificationService], error: PostSyncCommandError) -> None:
    "Only the channels, because the log has told the terminal already."
    channels = [service for service in services if service.CHANNEL]
    _notify_each(channels, lambda channel: channel.notify_about_error(error))


def notify_about_left_out_courses(service: NotificationService, courses: list[LeftOutCourse]) -> bool:
    "@return: Whether the service is a channel and has received it"
    if not service.CHANNEL or not service.sends_error_reports():
        return False
    return not _notify_each([service], lambda channel: channel.notify_about_left_out_courses(courses))


def _notify_each(
    services: list[NotificationService], notify: Callable[[NotificationService], None]
) -> list[NotificationService]:
    "Return the services that failed."
    failed = []
    for service in services:
        try:
            notify(service)
        except Exception as error:
            service.report_failure(error)
            failed.append(service)
    return failed
