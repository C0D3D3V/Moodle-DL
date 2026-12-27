"""Send to all notification channels. A channel that fails is reported and never stops the others."""

import logging
from typing import Callable, List

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.task import Task
from moodle_dl.notifications.notification_service import NotificationService


def notify_about_pending_changes(services: List[NotificationService], database: StateRecorder) -> bool:
    """
    Send the changes that were not sent yet and return whether there were any.
    If every configured remote channel fails, the changes stay pending for the next run.
    """
    changes = database.changes_to_notify()
    if not changes:
        return False

    failed = _notify_each(services, lambda service: service.notify_about_changes_in_moodle(changes))
    remote = [service for service in services if service.CHANNEL and service.is_configured()]
    if remote and all(service in failed for service in remote):
        logging.warning('No notification channel could be reached. The changes are sent again on the next run.')
    else:
        database.notified(changes)
    return True


def notify_about_failed_downloads(services: List[NotificationService], failed_downloads: List[Task]) -> None:
    if failed_downloads:
        _notify_each(services, lambda service: service.notify_about_failed_downloads(failed_downloads))


def notify_about_error(services: List[NotificationService], error_description: str) -> None:
    _notify_each(services, lambda service: service.notify_about_error(error_description))


def _notify_each(
    services: List[NotificationService], notify: Callable[[NotificationService], None]
) -> List[NotificationService]:
    "Return the services that failed."
    failed = []
    for service in services:
        try:
            notify(service)
        except Exception as error:
            logging.error('%s failed: %s', type(service).__name__, error)
            failed.append(service)
    return failed
