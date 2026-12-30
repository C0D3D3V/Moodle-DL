"""What the window knows about updates. The page Download and the settings show the same, so nothing runs twice."""

import logging
from dataclasses import asdict
from datetime import datetime, timedelta
from enum import Enum, auto

from PySide6.QtCore import QCoreApplication, QDate, QObject, Signal

from moodle_dl.core.updates import (
    NewProgram,
    UpdateError,
    UpdateProblem,
    fetch_new_program,
    fetch_new_version_for_videos,
    install_update_for_videos,
    installed_version_for_videos,
)
from moodle_dl.gui.gui_settings import open_gui_settings
from moodle_dl.gui.i18n import locale_of_the_texts
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import AsyncWorker
from moodle_dl.packaged_program import is_packaged
from moodle_dl.part_for_videos import folder_of_updates, version_numbers, version_that_failed_at_the_start
from moodle_dl.version import __version__

BETWEEN_TWO_LOOKS = timedelta(days=7)
QUIET_AFTER_REMIND_ME = timedelta(days=28)


class Step(Enum):
    "Of the update for videos"

    NONE = auto()
    RUNNING = auto()
    INSTALLED = auto()
    NOTHING_NEWER = auto()
    FAILED = auto()


class _UpdateWorker(AsyncWorker):
    def leave(self) -> None:
        self.cancel()


class _LookWorker(_UpdateWorker):
    # NewProgram, or the version of the update for videos. None if there is nothing newer
    program_known = Signal(object)
    videos_known = Signal(object)
    # Whether every website has answered
    look_finished = Signal(bool)

    def __init__(self, asks_for_program: bool, asks_for_videos: bool) -> None:
        super().__init__()
        self._requests = []
        if asks_for_program:
            self._requests.append((fetch_new_program, self.program_known))
        if asks_for_videos:
            self._requests.append((fetch_new_version_for_videos, self.videos_known))

    async def do_work(self) -> None:
        has_every_answer = True
        for fetch, known in self._requests:
            try:
                known.emit(await fetch())
            except UpdateError as error:
                logging.info('Looking for updates failed: %s', error)
                has_every_answer = False
        self.look_finished.emit(has_every_answer)


class _InstallWorker(_UpdateWorker):
    # Its version, or None if there is nothing newer
    installed = Signal(object)
    failed = Signal(object)

    async def do_work(self) -> None:
        try:
            self.installed.emit(await install_update_for_videos())
        except UpdateError as error:
            self.failed.emit(error)


class Updates(QObject):
    # Everything that is shown can be different now.
    changed = Signal()
    # The user has asked for it and shall hear the result.
    look_finished = Signal()

    def __init__(self, parent: QObject | None) -> None:
        super().__init__(parent)
        self.can_update_videos = is_packaged()
        self.step = Step.NONE
        self.is_looking = False
        self.has_look_failed = False
        self._error: UpdateError | None = None
        self._has_window_looked = False
        self._settings = open_gui_settings()
        self._look = WorkerSlot(self)
        self._installation = WorkerSlot(self)
        # Remembered, because asking for it reads the whole update.
        self.version_for_videos = ''
        self._read_version_for_videos()
        self._remember_failed_start()

    def _read_version_for_videos(self) -> None:
        if self.can_update_videos:
            self.version_for_videos = installed_version_for_videos()

    def _remember_failed_start(self) -> None:
        "As after a failed trial, only the settings offer this version again."
        version = version_that_failed_at_the_start()
        if version:
            self._remember_failed_version(version)
            if version_numbers(version) > version_numbers(self._load('videos/version')):
                self._save('videos/version', version)

    def _remember_failed_version(self, version: str) -> None:
        self._save('videos/failed_version', version)
        # Another Moodle-DL can work with it.
        self._save('videos/failed_with_moodle_dl', __version__)

    @property
    def is_weekly_look_wanted(self) -> bool:
        return self._load('weekly_look') != 'no'

    def set_weekly_look(self, is_wanted: bool) -> None:
        self._save('weekly_look', 'yes' if is_wanted else 'no')
        self.changed.emit()

    @property
    def new_program(self) -> NewProgram | None:
        version, file_name = self._load('program/version'), self._load('program/file_name')
        return NewProgram(version, file_name) if version_numbers(version) > version_numbers(__version__) else None

    @property
    def new_version_for_videos(self) -> str | None:
        version = self._load('videos/version')
        is_newer = version_numbers(version) > version_numbers(self.version_for_videos)
        return version if self.can_update_videos and is_newer else None

    @property
    def program_looked_at(self) -> datetime | None:
        return self._load_time('program/looked_at')

    @property
    def videos_looked_at(self) -> datetime | None:
        return self._load_time('videos/looked_at')

    def is_hint_wanted(self, are_videos_chosen: bool) -> bool:
        quiet_since = self._load_time('quiet_since')
        if not self.is_weekly_look_wanted or _is_younger_than(QUIET_AFTER_REMIND_ME, quiet_since):
            return False
        return self.new_program is not None or (
            are_videos_chosen and self.new_version_for_videos is not None and not self._has_newest_failed()
        )

    def can_help_after_a_failed_video(self) -> bool:
        if not self.can_update_videos:
            return False
        if self.new_version_for_videos is not None:
            return not self._has_newest_failed()
        if self.step in (Step.RUNNING, Step.INSTALLED):
            return True
        looked_at = self.videos_looked_at
        return looked_at is None or looked_at.date() != _now().date()

    def _has_newest_failed(self) -> bool:
        return (
            self.new_version_for_videos == self._load('videos/failed_version')
            and self._load('videos/failed_with_moodle_dl') == __version__
        )

    def look_once_a_week(self) -> None:
        "For the start of the window. The first time, only the date is remembered, and nobody is asked."
        if self._has_window_looked or not self.is_weekly_look_wanted:
            return
        self._has_window_looked = True
        first_start = self._load_time('first_start')
        if first_start is None:
            first_start = _now()
            self._save('first_start', first_start.isoformat())
        is_program_due, is_videos_due = (
            not _is_younger_than(BETWEEN_TWO_LOOKS, looked_at or first_start)
            for looked_at in (self.program_looked_at, self.videos_looked_at)
        )
        if is_program_due or (is_videos_due and self.can_update_videos):
            self._start_to_look(is_program_due, is_videos_due, is_asked_by_user=False)

    def look_now(self) -> None:
        if not self.is_looking:
            self.is_looking = True
            self.has_look_failed = False
            self.forget_old_result()
            self._start_to_look(True, True, is_asked_by_user=True)
            self.changed.emit()

    def _start_to_look(self, is_program_wanted: bool, is_videos_wanted: bool, is_asked_by_user: bool) -> None:
        self._read_version_for_videos()

        def end(has_every_answer: bool) -> None:
            self.is_looking = False
            if is_asked_by_user:
                self.has_look_failed = not has_every_answer
            self.changed.emit()
            if is_asked_by_user:
                self.look_finished.emit()

        self._look.start(
            _LookWorker(is_program_wanted, is_videos_wanted and self.can_update_videos),
            {
                'program_known': self._remember_program,
                'videos_known': self._remember_videos,
                'look_finished': end,
                'error_occurred': lambda _error: end(False),
            },
        )

    def _remember_program(self, program: NewProgram | None) -> None:
        for name, value in asdict(program or NewProgram('', '')).items():
            self._save(f'program/{name}', value)
        self._save('program/looked_at', _now().isoformat())

    def _remember_videos(self, version: str | None) -> None:
        self._save('videos/version', version or '')
        self._save('videos/looked_at', _now().isoformat())
        if version is not None and self.step is Step.NOTHING_NEWER:
            self.step = Step.NONE

    def be_quiet(self) -> None:
        self._save('quiet_since', _now().isoformat())
        self.changed.emit()

    def install(self) -> None:
        if self.step in (Step.RUNNING, Step.INSTALLED):
            return
        self.step = Step.RUNNING
        self._installation.start(
            _InstallWorker(),
            {
                'installed': self._on_installed,
                'failed': self._on_failed,
                'error_occurred': lambda error: self._on_failed(UpdateError(UpdateProblem.DOES_NOT_WORK, error)),
            },
        )
        self.changed.emit()

    def _on_installed(self, version: str | None) -> None:
        self._read_version_for_videos()
        self._remember_videos(None)
        if version is not None:
            self._remember_failed_version('')
        self.step = Step.NOTHING_NEWER if version is None else Step.INSTALLED
        self.changed.emit()

    def _on_failed(self, error: UpdateError) -> None:
        self._error = error
        self.step = Step.FAILED
        if error.version:
            self._remember_videos(error.version)
        if error.problem is UpdateProblem.DOES_NOT_WORK:
            self._remember_failed_version(error.version)
        self.changed.emit()

    def forget_old_result(self) -> None:
        "Not a running or finished update"
        if self.step in (Step.FAILED, Step.NOTHING_NEWER):
            self.step = Step.NONE
            self.changed.emit()

    def describe_step(self) -> tuple[str, str]:
        "@return: The text and its level, one of `theme.LEVELS`"
        if self.step is Step.RUNNING:
            return self.tr('The update for videos is downloaded and tried out. This can take a minute...'), 'info'
        if self.step is Step.INSTALLED:
            return self.tr('The update for videos is there. Moodle-DL uses it after a restart.'), 'success'
        problem = self._error.problem
        if problem is UpdateProblem.NOT_REACHED:
            text = self.tr(
                'The update could not be downloaded. Check your internet connection and try again. Nothing was changed.'
            )
        elif problem is UpdateProblem.DAMAGED:
            text = self.tr(
                'The update did not arrive complete, so Moodle-DL does not use it. Try again later. Nothing was'
                ' changed.'
            )
        elif problem is UpdateProblem.NOT_SAVED:
            text = self.tr(
                'The update could not be saved. Maybe the disk is full, or Moodle-DL may not write to this folder: {}.'
                ' Nothing was changed.'
            ).format(folder_of_updates())
            text += f' {self._error}'
        else:
            text = self.tr(
                'The new update does not work with this Moodle-DL. So Moodle-DL goes on with the part for videos from'
                ' {}.'
            ).format(date_of_version(self.version_for_videos))
            return text, 'warning'
        return text, 'error'

    def stop(self) -> None:
        "The window closes. Nothing half finished is ever used."
        for slot in (self._look, self._installation):
            slot.leave()
            slot.shut_down()

    def _load(self, name: str) -> str:
        return str(self._settings.value(f'updates/{name}') or '')

    def _load_time(self, name: str) -> datetime | None:
        try:
            time = datetime.fromisoformat(self._load(name))
        except ValueError:
            return None
        # One with a time zone can not be compared with _now().
        return time if time.tzinfo is None else None

    def _save(self, name: str, value: str) -> None:
        self._settings.setValue(f'updates/{name}', value)


def _now() -> datetime:
    return datetime.now()


def _is_younger_than(age: timedelta, time: datetime | None) -> bool:
    "A time in the future comes from a wrong clock."
    return time is not None and timedelta(0) <= _now() - time < age


def date_of_version(version: str) -> str:
    "The version of yt-dlp is the day of its release."
    numbers = version_numbers(version)[:3]
    date = QDate(*numbers) if len(numbers) == 3 else QDate()
    return _date_text(date) if date.isValid() else version


def date_text(time: datetime) -> str:
    return _date_text(QDate(time.year, time.month, time.day))


def _date_text(date: QDate) -> str:
    # The order of the parts, and dots or commas. The names of the months come from Qt, in the language of the texts.
    pattern = QCoreApplication.translate('Updates', 'd MMMM yyyy')
    return locale_of_the_texts().toString(date, pattern)
