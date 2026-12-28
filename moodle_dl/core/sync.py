"""
One sync: plan_sync() finds out what is new, download() brings it, send_news() tells the user. sync() does all three.
The errors that end a run are those of the requests, the database and the disk, see classify_failed_run().
"""

import asyncio
import logging
from dataclasses import dataclass

from moodle_dl.core.run_control import RunControl, RunPhase, RunStoppedError
from moodle_dl.core.session import Session
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.downloader.task import Task
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.notifications.notification_service import NotificationService
from moodle_dl.notifications.notifier import (
    notify_about_error,
    notify_about_failed_downloads,
    notify_about_pending_changes,
)
from moodle_dl.types import Course


@dataclass(frozen=True)
class SyncPlan:
    # Only with the files that are new, changed, moved or deleted
    courses: list[Course]
    database: StateRecorder
    # What the database knew when the scan ended, see StateRecorder.get_state_of_current_files()
    known_state: str


class OutdatedPlanError(Exception):
    "Another run has changed the files since the scan. The plan could bring files a second time."


async def plan_sync(session: Session, control: RunControl, keep_always_skipped: bool = False) -> SyncPlan:
    """
    Downloads nothing. With `full_sync` in the options of the session it reads everything again.
    @param keep_always_skipped: Also list the files in always_skip_files, for a preview that can restore them
    @raise RunStoppedError: The user has stopped it
    """
    with control.scan():
        logging.debug('Checking for changes for the configured Moodle-Account....')
        database = StateRecorder(session.config, session.opts)
        if None in session.config.get_userid_and_version():
            logging.info('Downloading account information')
        core_handler, user_id = session.connect()
        moodle = MoodleService(session.config, session.opts)
        courses = await moodle.fetch_state(database, keep_always_skipped, (core_handler, user_id))
    return SyncPlan(courses, database, database.get_state_of_current_files())


async def download(session: Session, plan: SyncPlan, control: RunControl) -> list[Task]:
    """
    After a stop, what has arrived stays and is known to the database, and the next sync finds the rest again. With
    `without_downloading_files` in the options of the session, all files only become known.
    @return: The failed downloads, without the files that the user skipped or stopped
    @raise OutdatedPlanError: Nothing was changed, and a new plan is needed
    """
    if plan.database.get_state_of_current_files() != plan.known_state:
        raise OutdatedPlanError
    logging.debug('Start downloading changed files...')
    service_class = FakeDownloadService if session.opts.without_downloading_files else DownloadService
    service = service_class(plan.courses, session.config, session.opts, plan.database)
    control.start_download(service)
    await service.real_run()
    return [task for task in service.get_failed_tasks() if not task.status.skip_requested]


def send_news(services: list[NotificationService], database: StateRecorder, failed_downloads: list[Task]) -> bool:
    """
    Also what an earlier run could not send. What no channel has received is sent again after the next run.
    @return: Whether there were changes to send
    """
    has_changes = notify_about_pending_changes(services, database)
    notify_about_failed_downloads(services, failed_downloads)
    return has_changes


def report_failed_run(services: list[NotificationService], error: BaseException) -> None:
    # Nobody needs a message about a run that he stopped himself. A pipe breaks if its reader ends, like `head`.
    if not isinstance(error, (KeyboardInterrupt, BrokenPipeError, RunStoppedError)):
        notify_about_error(services, error)


def sync(session: Session, control: RunControl, services: list[NotificationService]) -> list[Task]:
    """
    Blocks until its end, and must not be called inside an event loop. The caller hands an error to report_failed_run().
    @return: The failed downloads
    @raise RunStoppedError: The user has stopped it before the download. Later, a stop ends it early without an error.
    """
    plan = asyncio.run(plan_sync(session, control))
    failed_downloads = asyncio.run(download(session, plan, control))
    control.enter(RunPhase.NOTIFYING)
    has_changes = send_news(services, plan.database, failed_downloads)
    if not has_changes and not any(course.files for course in plan.courses):
        logging.info('No changes found for the configured Moodle-Account.')
    return failed_downloads
