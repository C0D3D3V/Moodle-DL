"""
One sync: plan_sync() finds out what is new, download() brings it, send_news() tells the user, and
run_post_sync_command() starts the command of the user. sync() does all of it.
The errors that end a run are those of the requests, the database and the disk, see classify_failed_run().
"""

import asyncio
import copy
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from moodle_dl.blocking_call import wait_for_blocking_call
from moodle_dl.core.left_out_courses import remember_left_out_courses, tell_about_left_out_courses
from moodle_dl.core.moved_moodle import follow_moved_moodle
from moodle_dl.core.post_sync_command import CommandResult, run_post_sync_command
from moodle_dl.core.run_control import RunControl, RunPhase, RunStoppedError
from moodle_dl.core.session import Session
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.downloader.stored_paths import StoredPaths, complete_interrupted_moves
from moodle_dl.downloader.task import Task
from moodle_dl.error_text import describe_error
from moodle_dl.moodle.always_skip import find_always_skipped_files
from moodle_dl.moodle.core_handler import CoreHandler
from moodle_dl.moodle.error_answers import REFUSED_ACCESS, UNKNOWN_TOKEN, MoodleErrorAnswer
from moodle_dl.moodle.login_guard import LoggedOutError, LoginNeededError, RefusedFileError, RefusedRedirectError
from moodle_dl.moodle.moodle_service import MoodleService, ScannedCourses
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.moodle.saved_placeholders import replace_saved_placeholders
from moodle_dl.notifications.notification_service import NotificationService
from moodle_dl.notifications.notifier import (
    notify_about_error,
    notify_about_failed_command,
    notify_about_failed_downloads,
    notify_about_pending_changes,
)
from moodle_dl.types import Course, File


@dataclass(frozen=True)
class SyncPlan:
    # Only with the files that are new, changed, moved or deleted
    courses: list[Course]
    database: StateRecorder
    # What the database knew when the scan ended, see StateRecorder.get_state_of_current_files()
    known_state: str
    # Those of the courses that are not downloaded, see find_files_to_move()
    files_to_move: tuple[File, ...] = ()
    scanned_courses: ScannedCourses = ScannedCourses()


class OutdatedPlanError(Exception):
    "Another run has changed the files since the scan. The plan could bring files a second time."


async def plan_sync(session: Session, control: RunControl, keep_always_skipped: bool = False) -> SyncPlan:
    """
    Downloads nothing. With `full_sync` in the options of the session it reads everything again.
    @param keep_always_skipped: Also list the files in always_skip_files, for a preview that can restore them
    @raise RunStoppedError: The user has stopped it
    @raise LoginNeededError: The Moodle does not know the saved login any more, or it leads to another server
    @raise UnreadableChoiceError: Moodle was not asked for anything.
    @raise UnreadableSettingError: The same
    """
    with control.scan():
        session.config.check_settings_of_a_run()
        logging.debug('Checking for changes for the configured Moodle-Account....')
        follow_moved_moodle(session)
        database = session.open_database()
        moodle = MoodleService(session.config, session.opts)
        async with moodle.recognising_expired_login_in_a_scan():
            connection = await wait_for_blocking_call(session.connect)
            courses = await find_changes(moodle, database, keep_always_skipped, connection)
    scanned_courses = remember_left_out_courses(database, moodle.scanned_courses)
    return SyncPlan(courses, database, database.get_state_of_current_files(), scanned_courses=scanned_courses)


async def find_changes(
    moodle: MoodleService,
    database: StateRecorder,
    keep_always_skipped: bool = False,
    connection: tuple[CoreHandler, int] | None = None,
) -> list[Course]:
    "MoodleService.fetch_state() for the files as they are on the disk, also after a killed run"
    complete_interrupted_moves(database)
    changes = await moodle.fetch_state(database, keep_always_skipped, connection)
    return StoredPaths(database).leave_out_waiting_moves(changes)


def find_files_to_move(session: Session, plan: SyncPlan) -> tuple[File, ...]:
    "Files that only get another place on the disk, because their old copy is still there"
    courses = []
    for course in plan.courses:
        if moved := [file for file in course.files if file.moved and not file.deleted]:
            course_with_moves = copy.copy(course)
            course_with_moves.files = moved
            courses.append(course_with_moves)
    if not courses:
        return ()
    try:
        service = DownloadService(courses, session.config, session.opts, plan.database)
    except (OSError, sqlite3.Error) as error:
        logging.debug('The files that only move are counted as downloads: %s', describe_error(error))
        return ()
    return tuple(task.file for task in service.all_tasks if task.is_local_move)


async def download(session: Session, plan: SyncPlan, control: RunControl) -> list[Task]:
    """
    After a stop, what has arrived stays and is known to the database, and the next sync finds the rest again. With
    `without_downloading_files` in the options of the session, all files only become known.
    @return: The failed downloads, without the files that the user skipped or stopped
    @raise OutdatedPlanError: Nothing was changed, and a new plan is needed
    @raise UnreadableSettingError: Somebody has damaged a setting since the scan, and nothing was changed
    """
    session.config.check_settings_of_a_run()
    if plan.database.get_state_of_current_files() != plan.known_state:
        raise OutdatedPlanError
    logging.debug('Start downloading changed files...')
    service_class = FakeDownloadService if session.opts.without_downloading_files else DownloadService
    service = service_class(plan.courses, session.config, session.opts, plan.database)
    control.start_download(service)
    await service.run()
    if not session.opts.without_downloading_files:
        replace_saved_placeholders(plan.database)
    return [task for task in service.get_failed_tasks() if not task.status.skip_requested]


async def find_needed_login(
    session: Session, failed_downloads: list[Task], control: RunControl
) -> tuple[LoginNeededError | None, list[Task]]:
    """
    Call it after a download, because the files that come after the end of a login only fail. After a stop, the
    Moodle is not asked, because it can be silent for minutes, and the next scan finds out.
    @return: The error for report_failed_run(), and the failed downloads that it does not explain
    """
    with_token = [task for task in failed_downloads if task.sends_token]
    refused = [task for task in with_token if _is_refused_by_moodle(task.status.error)]
    led_away = [task for task in with_token if _is_led_away(task.status.error)]
    if not refused and not led_away:
        return None, failed_downloads
    try:
        saved_token = session.config.get_token()
    except LoggedOutError as error:
        return error, _without(failed_downloads, refused + led_away)
    if with_token[0].opts.token != saved_token:
        # The user has logged in again during the download, and it went on with the old token.
        return None, _without(failed_downloads, refused + led_away)
    try:
        await control.ask(MoodleService(session.config, session.opts).check_that_login_is_valid)
    except RunStoppedError:
        logging.debug('The login was not checked, because the run was stopped')
    except RefusedRedirectError as error:
        return error, _without(failed_downloads, led_away)
    except LoginNeededError as error:
        return error, _without(failed_downloads, refused)
    except (RequestRejectedError, ConnectionError) as error:
        logging.debug('Moodle does not say whether the login is still valid: %s', describe_error(error))
    return None, failed_downloads


def _is_refused_by_moodle(error: Exception | None) -> bool:
    return isinstance(error, MoodleErrorAnswer) and error.code in (UNKNOWN_TOKEN, REFUSED_ACCESS)


def _is_led_away(error: Exception | None) -> bool:
    return isinstance(error, RefusedFileError) and error.is_led


def _without(tasks: list[Task], explained: list[Task]) -> list[Task]:
    return [task for task in tasks if task not in explained]


def send_news(
    services: list[NotificationService], database: StateRecorder, failed_downloads: list[Task]
) -> list[Course]:
    """
    Also what an earlier run could not send. What no channel has received is sent again after the next run.
    @return: The changes that there were to send
    """
    changes = notify_about_pending_changes(services, database)
    notify_about_failed_downloads(services, failed_downloads)
    return changes


def is_news_overdue(session: Session, plan: SyncPlan) -> bool:
    "Whether news of an earlier run still wait, and no download comes that sends them, because the scan found no file."
    always_skip_files = session.config.get_always_skip_files()
    has_new_files = any(
        sum(not file.deleted for file in course.files) > len(find_always_skipped_files(course, always_skip_files))
        for course in plan.courses
    )
    return not has_new_files and bool(plan.database.changes_to_notify())


def report_failed_run(services: list[NotificationService], error: BaseException) -> None:
    # Nobody needs a message about a run that he stopped himself. A pipe breaks if its reader ends, like `head`.
    if not isinstance(error, (KeyboardInterrupt, BrokenPipeError, RunStoppedError)):
        notify_about_error(services, error)


def report_failed_command(services: list[NotificationService], result: CommandResult) -> None:
    "Does nothing if the command has worked, or was stopped."
    if result.failure is not None:
        notify_about_failed_command(services, result.failure)


def sync(
    session: Session,
    control: RunControl,
    services: list[NotificationService],
    on_needed_login: Callable[[LoginNeededError], None] = lambda _error: None,
) -> list[Task]:
    """
    Blocks until its end, and must not be called inside an event loop. The caller hands an error to report_failed_run().
    @param on_needed_login: Tells it before the command of the user runs, which can need an hour. Each
        LoginNeededError that this function raises was handed to it before.
    @return: The failed downloads
    @raise RunStoppedError: The user has stopped it before the download. Later, a stop ends it early without an error.
    @raise LoginNeededError: Also after a part of the files has arrived, and after the news about them were sent
    """
    try:
        plan = asyncio.run(plan_sync(session, control))
        failed_downloads = asyncio.run(download(session, plan, control))
    except LoginNeededError as error:
        on_needed_login(error)
        raise
    needed_login, failed_downloads = asyncio.run(find_needed_login(session, failed_downloads, control))
    control.enter(RunPhase.NOTIFYING)
    changes = send_news(services, plan.database, failed_downloads)
    try:
        if needed_login is None:
            tell_about_left_out_courses(services, plan.database, plan.scanned_courses)
        else:
            on_needed_login(needed_login)
    except (Exception, SystemExit):
        # The next run does not give these changes to the command again.
        _run_command(session, control, services, changes)
        raise
    _run_command(session, control, services, changes)
    if needed_login is not None:
        raise needed_login
    if not changes and not any(course.files for course in plan.courses):
        if plan.scanned_courses.have_all_unreadable_options:
            logging.info('No course was scanned.')
        elif plan.scanned_courses.left_out or plan.scanned_courses.missed:
            logging.info('No changes found in the other courses of the configured Moodle-Account.')
        else:
            logging.info('No changes found for the configured Moodle-Account.')
    return failed_downloads


def _run_command(
    session: Session, control: RunControl, services: list[NotificationService], changes: list[Course]
) -> None:
    result = run_post_sync_command(session, changes, control)
    if result is not None:
        report_failed_command(services, result)
