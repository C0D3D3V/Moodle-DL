import logging
import sqlite3
from collections.abc import Collection
from dataclasses import replace
from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMenu, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from moodle_dl.bundled_tools import is_ffmpeg_missing
from moodle_dl.config import ConfigHelper
from moodle_dl.config_reading import UnreadableSettingError
from moodle_dl.core.errors import LoggedOutError, LoginNeededError
from moodle_dl.core.left_out_courses import close_the_hint, find_courses_for_the_hint
from moodle_dl.core.moved_folder import Move
from moodle_dl.core.post_sync_command import CommandResult, will_run_after_a_download
from moodle_dl.core.run_lock import RunLockedError, check_that_no_run_is_going_on
from moodle_dl.core.session import Session
from moodle_dl.core.skipping import always_skip, identify, skip_this_time, stop_skipping
from moodle_dl.core.sync import SyncPlan
from moodle_dl.error_text import describe_error
from moodle_dl.failures import ArchiveNotMovedError, RunFailureKind, classify_failed_run, describe_failed_run
from moodle_dl.gui.accessibility import announce, prefers_reduced_motion
from moodle_dl.gui.dialogs import run_dialog
from moodle_dl.gui.dialogs.confirm import confirm, tell
from moodle_dl.gui.dialogs.full_scan import FullScanDialog
from moodle_dl.gui.dialogs.go_on_anyway import (
    CanNotGoOnError,
    doubt_about_the_other_run,
    go_on_anyway_button,
    make_folder_free,
)
from moodle_dl.gui.dialogs.moved_folder import MoveAnswer, ask_about_move
from moodle_dl.gui.i18n import key_text, size_text
from moodle_dl.gui.icon_loader import set_icon
from moodle_dl.gui.later import call_later
from moodle_dl.gui.open_link import open_link
from moodle_dl.gui.pages.chosen_courses_texts import advise_to_choose_courses, describe_courses_not_listed
from moodle_dl.gui.pages.download_models import PreviewTableModel, TaskTableModel, usable_size
from moodle_dl.gui.pages.failed_files_texts import advise_after_failures, is_scan_worth_it_after
from moodle_dl.gui.pages.scan_failure_texts import explain_failed_scan
from moodle_dl.gui.theme import SPACE, SPACE_BESIDE_A_PAGE, SPACE_LARGE, set_kind
from moodle_dl.gui.updates import Updates
from moodle_dl.gui.widgets.command_after_download import CommandMessage, CommandState
from moodle_dl.gui.widgets.empty_state import EmptyState
from moodle_dl.gui.widgets.file_table import SELECT_ALL_KEY, FileTable
from moodle_dl.gui.widgets.forms import button, text_label
from moodle_dl.gui.widgets.left_out_courses_message import LeftOutCoursesMessage
from moodle_dl.gui.widgets.login_needed import LoginNeededMessage
from moodle_dl.gui.widgets.long_lists import join_first_names
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import bring_into_sight, page_scroll_around
from moodle_dl.gui.widgets.run_panel import RunPanel
from moodle_dl.gui.widgets.skip_bar import SkipBar
from moodle_dl.gui.widgets.switched_off_message import SwitchedOffMessage
from moodle_dl.gui.widgets.unencrypted_message import UnencryptedMessage
from moodle_dl.gui.widgets.unreadable_settings_texts import names_of_settings
from moodle_dl.gui.widgets.update_message import UpdateMessage
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import DownloadWorker, FetchWorker, LeftOutCoursesWorker, ReportWorker, WaitWorker
from moodle_dl.left_out_courses import LeftOutCourse
from moodle_dl.logging_setup import set_log_verbosity
from moodle_dl.types import Course, File


class Phase(Enum):
    """
    What the page does. A run is over only with DONE. A scan waits until the last run has ended, because both use the
    database and the folders. A scan and a download also wait for runs of other programs, see core/run_lock.py.
    """

    IDLE = auto()
    WAITING_FOR_THE_LAST_RUN = auto()
    SCANNING = auto()
    # The user stopped the scan, so only he starts the next one, unless he saves something.
    STOPPED = auto()
    WAITING_TO_SCAN = auto()
    PREVIEW = auto()
    # The list is still the preview.
    WAITING_TO_DOWNLOAD = auto()
    DOWNLOADING = auto()
    NOTIFYING = auto()
    DONE = auto()


_LETTERS_WITH_SHORTCUTS = 65

SCAN_KEY = 'F5'
START_KEY = 'Ctrl+D'

_SIGNALS_OF_THE_COMMAND = ('command_started', 'command_ended')


class DownloadPage(QWidget):
    course_choice_wanted = Signal()
    # With the id of a public course
    public_course_wanted = Signal(object)
    # With the id and the name of the course
    course_options_wanted = Signal(object, str)
    # With the key in config.json
    setting_wanted = Signal(str)

    def __init__(self, config: ConfigHelper, opts, updates: Updates) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self._updates = updates
        self._phase = Phase.IDLE
        # The found files or the result no longer fit to the settings.
        self._is_outdated = False
        # Whether the scan that runs, or starts next by itself, is a full one: the first scan with the flag --full-sync,
        # and the repetition of a full scan while its files still wait for the download.
        self._is_full_scan = opts.full_sync
        self._workers = WorkerSlot(self)
        self._workers.ended.connect(self._on_last_run_ended)
        self._download_worker = None
        # The one that can start the command
        self._run_worker: FetchWorker | DownloadWorker | None = None
        self._command = CommandState(self)
        self._command.got_slow.connect(self._on_command_got_slow)
        self._download_service = None
        self._is_cancelled = False
        self._is_scan_wanted_after_download = False
        self._has_skipped_files = False
        # The keys of the files that the user skipped only this time
        self._skipped_this_time: set[str] = set()
        # The list was replaced without the user, because another run changed something.
        self._is_list_replaced = False
        # Its own worker still sends news of an earlier run, and the download waits for that.
        self._waits_for_itself = False
        # The scan has found the folder in another place. Said once, with the result of the scan.
        self._has_followed_folder = self._has_followed_moodle = False
        # The answers to a move that is not clear
        self._accepted_move: Move | None = None
        self.keeps_old_paths = False
        self._is_asking_about_move = False
        # Its actions belong to the preview, so nothing starts by itself below it.
        self._is_menu_open = False
        self._plan = None
        # Of the last scan, without those that the user does not want to be told about again
        self._left_out_courses: list[LeftOutCourse] = []
        # The first field of the page Settings because of which the last scan has ended
        self._setting_to_correct = ''
        # Not sent again before a scan has worked, because the user sits in front of the window.
        self._reported_failure: RunFailureKind | None = None
        # Not among the workers of the runs: nobody waits for a report.
        self._reports = WorkerSlot(self)
        self._reports_of_left_out_courses = WorkerSlot(self)
        self._time_since_scan_start = QElapsedTimer()
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(500)
        self._poll_timer.timeout.connect(self._poll_status)

        self._setup_ui()
        self._setup_shortcuts()
        self._show_idle()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_BESIDE_A_PAGE, SPACE_LARGE, SPACE_BESIDE_A_PAGE, SPACE_LARGE)
        layout.setSpacing(SPACE)
        header = QHBoxLayout()
        header.addWidget(text_label(self.tr('Download'), 'title'), 1)
        self.shortcuts = text_label('', 'help')
        self.shortcuts.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.shortcuts, 2)
        # The dots say that a question comes first.
        self.full_scan_btn = button('full_scan', self.tr('Full scan...'), kind='flat')
        self.full_scan_btn.clicked.connect(self._on_full_scan)
        self._keep_place_when_hidden(self.full_scan_btn)
        header.addWidget(self.full_scan_btn)
        layout.addLayout(header)

        self.panel = RunPanel()
        self.panel.setObjectName('run_panel')
        self.stats_label = self.panel.details
        self.progress_bar = self.panel.progress_bar
        self.cancel_btn = button('cancel_download', self.tr('Cancel all'), 'x')
        self.cancel_btn.clicked.connect(self._on_cancel_all)
        self.stop_scan_btn = button('stop_scan', self.tr('Stop scan'), 'x')
        self.stop_scan_btn.clicked.connect(self._on_stop_scan)
        self.stop_command_btn = button('stop_command', self.tr('Stop command'), 'x')
        self.stop_command_btn.setAccessibleDescription(self.tr('Ends only the command. Your files stay.'))
        self.stop_command_btn.clicked.connect(self._on_stop_command)
        self.scan_btn = button('scan', self.tr('Scan Moodle'), 'search')
        self.scan_btn.clicked.connect(lambda: self._scan_for_the_user(is_full=False))
        self.start_btn = button('start_download', self.tr('Start download'), 'download', 'primary')
        self.start_btn.clicked.connect(self._on_start_download)
        self.open_moodle_btn = button('open_moodle', self.tr('Open Moodle'), 'globe', 'primary')
        self.open_moodle_btn.clicked.connect(self._on_open_moodle)
        self.choose_courses_btn = button('choose_courses', self.tr('Choose courses'), 'graduation-cap', 'primary')
        self.choose_courses_btn.clicked.connect(self.course_choice_wanted)
        self.open_settings_btn = button('open_settings', self.tr('Open settings'), 'settings', 'primary')
        self.open_settings_btn.clicked.connect(lambda: self.setting_wanted.emit(self._setting_to_correct))
        self.open_folder_btn = button('open_folder', self.tr('Open folder'), 'folder')
        self.open_folder_btn.clicked.connect(self._on_open_folder)
        self.stop_waiting_btn = button('stop_waiting', self.tr('Stop waiting'), 'x')
        self.stop_waiting_btn.clicked.connect(self._on_stop_waiting)
        self.go_on_btn = go_on_anyway_button()
        self.go_on_btn.clicked.connect(self._on_go_on_anyway)
        self._run_buttons = (
            self.cancel_btn,
            self.stop_scan_btn,
            self.stop_command_btn,
            self.go_on_btn,
            self.stop_waiting_btn,
            self.scan_btn,
            self.start_btn,
            self.open_moodle_btn,
            self.choose_courses_btn,
            self.open_folder_btn,
            self.open_settings_btn,
        )
        for run_button in self._run_buttons:
            self.panel.add_button(run_button)
        layout.addWidget(self.panel)
        self.browser_message = Message()
        layout.addWidget(self.browser_message)
        self.login_message = Message()
        layout.addWidget(self.login_message)
        self.pages_message = Message()
        self.pages_message.setObjectName('pages_message')
        layout.addWidget(self.pages_message)
        self.login_needed_message = LoginNeededMessage()
        layout.addWidget(self.login_needed_message)
        self.switched_off_message = SwitchedOffMessage()
        layout.addWidget(self.switched_off_message)
        self.unencrypted_message = UnencryptedMessage()
        self.unencrypted_message.permission_wanted.connect(self._ask_to_allow_servers)
        layout.addWidget(self.unencrypted_message)
        self.left_out_courses_message = LeftOutCoursesMessage()
        self.left_out_courses_message.course_wanted.connect(self._open_course)
        self.left_out_courses_message.public_course_wanted.connect(self.public_course_wanted)
        self.left_out_courses_message.options_wanted.connect(self.course_options_wanted)
        self.left_out_courses_message.course_choice_wanted.connect(self.course_choice_wanted)
        self.left_out_courses_message.hide_btn.clicked.connect(self._stop_showing_left_out_courses)
        layout.addWidget(self.left_out_courses_message)
        self.command_message = CommandMessage()
        layout.addWidget(self.command_message)
        self.update_message = UpdateMessage(self._updates)
        self._updates.changed.connect(self._leave_main_button_to_the_restart)
        layout.addWidget(self.update_message)

        self.skip_bar = SkipBar()
        self.skip_bar.skip_this_time.connect(lambda: self._skip_entries(self._preview_model.selected_rows()))
        self.skip_bar.always_skip.connect(lambda: self._always_skip_entries(self._preview_model.selected_rows()))
        layout.addWidget(self.skip_bar)
        self.skip_message = Message()
        self.skip_message.setObjectName('skip_message')
        layout.addWidget(self.skip_message)

        self._preview_model = PreviewTableModel()
        self._task_model = TaskTableModel()
        self.table_view = FileTable()
        self.table_view.setObjectName('files')
        self.table_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table_view.customContextMenuRequested.connect(self._on_table_context_menu)
        self.table_view.row_action_requested.connect(self._on_row_action)
        self._preview_model.dataChanged.connect(self._show_ticks)
        self._preview_model.modelReset.connect(self._show_ticks)
        self.empty_state = EmptyState()
        self._list_area = QStackedWidget()
        self._list_area.addWidget(self.empty_state)
        self._list_area.addWidget(self.table_view)
        layout.addWidget(self._list_area, 1)

    @staticmethod
    def _keep_place_when_hidden(widget: QWidget) -> None:
        size_policy = widget.sizePolicy()
        size_policy.setRetainSizeWhenHidden(True)
        widget.setSizePolicy(size_policy)

    def _setup_shortcuts(self) -> None:
        for key, target in ((SCAN_KEY, self.scan_btn), (START_KEY, self.start_btn)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(lambda target=target: target.isVisible() and target.click())
            target.setToolTip(key_text(key))

    # -------------------------------------------------------------------
    # What the page shows in each state
    # -------------------------------------------------------------------

    def _report_state(self, details: str = '', keeps_place_in_the_list: bool = False) -> None:
        "A new state is read out loud, and is in sight also if the user has scrolled down in a small window."
        announce(self, '. '.join(text for text in (self.panel.headline.text(), details) if text))
        if not keeps_place_in_the_list:
            self.table_view.scrollToTop()
        if scroll := page_scroll_around(self):
            scroll.show_top()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # In more than one line, it would take room from the list. The tooltips of the buttons have the keys too.
        self.shortcuts.setVisible(self.width() > _LETTERS_WITH_SHORTCUTS * self.fontMetrics().averageCharWidth())

    def _show_buttons(self, *buttons: QPushButton) -> None:
        "Only the actions that make sense now. The last one is the next step of the user, and takes over the focus."
        # Not hasFocus(), which is false until the window is active again after a dialog.
        had_focus = self.window().focusWidget() in (self.panel, self.full_scan_btn, *self._run_buttons)
        for run_button in self._run_buttons:
            run_button.setVisible(run_button in buttons)
            run_button.setEnabled(run_button in buttons)
        self._show_whether_the_command_is_stopping()
        self.full_scan_btn.setVisible(self.scan_btn in buttons)
        shortcuts = [
            text
            for run_button, text in (
                (self.scan_btn, self.tr('F5 scans')),
                (self.start_btn, self.tr('{} starts the download').format(key_text(START_KEY))),
            )
            if run_button in buttons
        ]
        self.shortcuts.setText(', '.join(shortcuts))
        if had_focus:
            # Without a next step the panel keeps the focus, so that the keyboard goes on from here.
            is_next_step = buttons and buttons[-1] not in (self.stop_scan_btn, self.stop_command_btn)
            (buttons[-1] if is_next_step else self.panel).setFocus()

    def _show_whether_the_command_is_stopping(self) -> None:
        self.stop_command_btn.setText(self.tr('Stopping...') if self._command.is_stopping else self.tr('Stop command'))
        if self._command.is_stopping:
            self.stop_command_btn.setEnabled(False)

    def _offer_scan(self, is_first: bool, is_next_step: bool) -> None:
        self.scan_btn.setText(self.tr('Scan Moodle') if is_first else self.tr('Scan again'))
        set_kind(self.scan_btn, 'primary' if is_next_step else '')
        set_icon(self.scan_btn, 'search' if is_first else 'refresh-cw', 'on_accent' if is_next_step else 'ink')

    def _show_idle(self) -> None:
        self.panel.show_state(
            'search',
            'accent',
            self.tr('Ready to look for new files'),
            self.tr('Moodle-DL compares your courses with the files on this computer.'),
        )
        self.empty_state.show_reason(
            'search',
            'accent',
            self.tr('No scan yet'),
            self.tr('New files appear here. Nothing is downloaded before you say so.'),
        )
        self._show_list(False)
        self.progress_bar.hide()
        self._offer_scan(is_first=True, is_next_step=True)
        self._show_buttons(self.scan_btn)

    def _show_scanning(self) -> None:
        if self._is_list_replaced:
            details = self.tr(
                'Moodle-DL has also run somewhere else in the meantime, so your list was no longer right. Your download'
                ' has not started yet.'
            )
        elif self._is_full_scan:
            details = self.tr('This can take some minutes if your forums have many posts.')
        else:
            details = self.tr('This can take a minute if you have many courses.')
        self.panel.show_state(
            'loader-circle',
            'accent',
            self.tr('The full scan is running...') if self._is_full_scan else self.tr('Looking for new files...'),
            details,
        )
        self.empty_state.show_reason(
            'loader-circle',
            'accent',
            self.tr('Asking Moodle about your courses'),
            self.tr('You can keep using your computer. The list appears when the scan has finished.'),
        )
        self._show_list(False)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(not prefers_reduced_motion())
        self._show_buttons(self.stop_scan_btn)
        self._report_state(details if self._is_list_replaced else '')

    def _show_moving_to_new_address(self) -> None:
        self.panel.show_state('loader-circle', 'accent', self.tr('Your files are getting the new address...'), '')
        self.empty_state.show_reason(
            'loader-circle', 'accent', self.tr('One moment'), self.tr('Then the scan goes on by itself.')
        )
        self._report_state()

    def _show_waiting_for_the_last_run(self, is_announced: bool = True) -> None:
        self.panel.show_state(
            'clock',
            'accent',
            self.tr('The last run is still ending...'),
            self._command.describe_wait_for_a_scan(),
        )
        self.empty_state.show_reason(
            'clock', 'accent', self.tr('One moment'), self.tr('Two runs at the same time could save a file twice.')
        )
        self._show_list(False)
        self.progress_bar.hide()
        self._show_buttons(*self._button_of_a_slow_command(), self.stop_waiting_btn)
        if is_announced:
            self._report_state()

    def _button_of_a_slow_command(self) -> tuple[QPushButton, ...]:
        return (self.stop_command_btn,) if self._command.is_shown_as_running else ()

    def _show_stopped_scan(self) -> None:
        if self._is_full_scan:
            headline = self.tr('You stopped the full scan')
            details = self.tr(
                'Nothing was downloaded. "Scan again" starts a normal scan, "Full scan..." starts the full one from the'
                ' beginning.'
            )
        else:
            headline = self.tr('You stopped the scan')
            details = self.tr('Nothing was downloaded. The next scan starts from the beginning.')
        self.panel.show_state('x', 'muted', headline, details)
        self.empty_state.show_reason(
            'search', 'accent', self.tr('No list yet'), self.tr('It appears when a scan has finished.')
        )
        self._show_list(False)
        self.progress_bar.hide()
        self._offer_scan(is_first=False, is_next_step=True)
        self._show_buttons(self.scan_btn)
        self._report_state(details)

    def _show_waiting(self, doubt: str, can_go_on: bool) -> None:
        "`doubt` is what to know if the other run perhaps does not work any more, or empty."
        if self._phase == Phase.WAITING_TO_SCAN:
            details = self.tr(
                'The scan starts by itself as soon as it has finished there. Does it take long? Then look for a second'
                ' window of Moodle-DL or an open terminal, and end it there.'
            )
        else:
            details = self.tr(
                'The download starts by itself as soon as it has finished there, if your list is still right. Does it'
                ' take long? Then look for a second window of Moodle-DL or an open terminal, and end it there.'
            )
        details = f'{details} {doubt}'.strip()
        self.panel.show_state('clock', 'accent', self.tr('Moodle-DL is also running somewhere else'), details)
        self.empty_state.show_reason(
            'clock', 'accent', self.tr('One moment'), self.tr('Two runs at the same time could save a file twice.')
        )
        self._show_list(self._shows_preview)
        self.progress_bar.hide()
        self._show_buttons(*([self.go_on_btn] if can_go_on else []), self.stop_waiting_btn)
        self._report_state(details, keeps_place_in_the_list=True)

    def _show_scan_error(self, error: BaseException, is_full: bool) -> None:
        details = explain_failed_scan(error, self.config)
        if is_full:
            details += ' ' + self.tr('"Scan again" starts a normal scan, "Full scan..." repeats the full one.')
        self.panel.show_state(
            'circle-alert',
            'error',
            self.tr('The full scan did not work') if is_full else self.tr('The scan did not work'),
            details,
        )
        technical_cause = error.__cause__ if isinstance(error, ArchiveNotMovedError) else error
        self.empty_state.show_reason(
            'circle-alert',
            'error',
            self.tr('Your files on this computer are not changed'),
            describe_failed_run(technical_cause),
        )
        self._show_list(False)
        self.progress_bar.hide()
        next_steps = []
        kind = classify_failed_run(error)
        if kind is RunFailureKind.BROWSER:
            next_steps = [self.open_moodle_btn]
        elif kind is RunFailureKind.CHOICE_OF_COURSES:
            next_steps = [self.choose_courses_btn]
        elif isinstance(error, UnreadableSettingError):
            next_steps = self._find_ways_to_correct(error.keys)
        self._offer_scan(is_first=False, is_next_step=not next_steps)
        self._show_buttons(self.scan_btn, *next_steps)
        self._report_state(details)

    def _find_ways_to_correct(self, keys: Collection[str]) -> list[QPushButton]:
        fields = [key for key in names_of_settings() if key in keys]
        self._setting_to_correct = fields[0] if fields else ''
        set_kind(self.open_folder_btn, '' if fields else 'primary')
        set_icon(self.open_folder_btn, 'folder', 'ink' if fields else 'on_accent')
        needs_an_editor = len(fields) < len(keys)
        return [*([self.open_folder_btn] if needs_an_editor else []), *([self.open_settings_btn] if fields else [])]

    def _show_scan_without_login(self) -> None:
        self.panel.show_state(
            'circle-alert',
            'error',
            self.tr('The full scan did not work') if self._is_full_scan else self.tr('The scan did not work'),
            '',
        )
        self.empty_state.show_reason(
            'circle-alert', 'error', self.tr('Your files on this computer are not changed'), ''
        )
        self._show_list(False)
        self.progress_bar.hide()
        self._offer_scan(is_first=False, is_next_step=False)
        self._show_buttons(self.scan_btn)
        self._report_state()

    @property
    def is_downloading(self) -> bool:
        return self._phase == Phase.DOWNLOADING

    @property
    def _shows_preview(self) -> bool:
        return self._phase in (Phase.PREVIEW, Phase.WAITING_TO_DOWNLOAD)

    def _show_preview(self) -> None:
        "The found files, or that there are none. Also after files were skipped."
        if self._phase == Phase.WAITING_TO_DOWNLOAD:
            if self._preview_model.get_remaining_courses():
                self._show_ticks()
                return
            self._end_waiting(Phase.PREVIEW)
        self.progress_bar.hide()
        remaining = [file for course in self._preview_model.get_remaining_courses() for file in course.files]
        skipped = self._preview_model.rowCount() - len(remaining)
        has_found_nothing = not self._preview_model.rowCount() and not self._has_skipped_files
        is_no_course_chosen = has_found_nothing and self._plan.scanned_courses.are_all_left_out
        if is_no_course_chosen:
            self._show_that_no_course_is_chosen()
        elif has_found_nothing and self._plan.scanned_courses.have_all_unreadable_options:
            self._show_that_no_course_was_scanned()
        elif has_found_nothing:
            self.panel.show_state(
                'circle-check',
                'success',
                self.tr('No new files'),
                self.tr('You have all files of the other courses and options that you ticked.')
                if self._left_out_courses or self._plan.scanned_courses.missed
                else self.tr('You have all files of the courses and options that you ticked.'),
            )
            self.empty_state.show_reason(
                'circle-check',
                'accent',
                self.tr('Nothing to do'),
                self.tr(
                    'Do you miss something? Under Courses you choose the courses and what is downloaded from them.'
                ),
            )
        elif not remaining:
            self.panel.show_state(
                'skip-forward', 'accent', self.tr('Nothing to download'), self.tr('You skip all files that were found.')
            )
            self.empty_state.show_reason(
                'skip-forward',
                'accent',
                self.tr('All files are skipped'),
                self.tr('Scan again to see the files that you skipped only this time.'),
            )
        else:
            moved_ids = {id(file) for file in self._plan.files_to_move}
            to_download = [file for file in remaining if id(file) not in moved_ids]
            number_of_moves = len(remaining) - len(to_download)
            size = size_text(sum(usable_size(file.content_filesize) for file in to_download))
            number_of_courses = len(self._preview_model.get_remaining_courses())
            if number_of_courses == 1:
                details = self.tr('{} in 1 course.').format(size)
            else:
                details = self.tr('{} in {} courses.').format(size, number_of_courses)
            if not to_download:
                details = self._count(
                    number_of_moves,
                    self.tr('It has another place on Moodle now, so your copy moves too. Nothing is downloaded.'),
                    self.tr('They have another place on Moodle now, so your copies move too. Nothing is downloaded.'),
                )
            elif number_of_moves:
                details += ' ' + self._count(
                    number_of_moves,
                    self.tr('1 of them only moves to another folder.'),
                    self.tr('{} of them only move to another folder.'),
                )
            if skipped:
                details += ' ' + self._count(
                    skipped, self.tr('1 more file is always skipped.'), self.tr('{} more files are always skipped.')
                )
            if to_download:
                headline = self._count(len(remaining), self.tr('1 file to download'), self.tr('{} files to download'))
            else:
                headline = self._count(len(remaining), self.tr('1 file to move'), self.tr('{} files to move'))
            self.panel.show_state('download', 'accent', headline, details)
        if sentence := self._describe_command_in_the_preview(bool(remaining)):
            self.panel.show_details(f'{self.panel.details.text()} {sentence}')
        if self._plan.scanned_courses.missed:
            sentence = self.left_out_courses_message.describe_missed_courses(self._plan.scanned_courses.missed)
            self.panel.show_details(f'{self.panel.details.text()} {sentence}')
        if self._is_list_replaced:
            reason = self.tr('The list is new, because Moodle-DL has also run somewhere else.')
            self.panel.show_details(f'{self.panel.details.text()} {reason}')
        if self._has_followed_folder:
            sentence = self.tr(
                'Your folder is in another place now. Moodle-DL has adjusted to that, your files are unchanged.'
            )
            self.panel.show_details(f'{self.panel.details.text()} {sentence}')
        if self._has_followed_moodle:
            sentence = self.tr(
                'Your Moodle has a new address now. Moodle-DL has adjusted to that, your files are unchanged.'
            )
            self.panel.show_details(f'{self.panel.details.text()} {sentence}')
        if self.left_out_courses_message.isHidden():
            # Only the end of a scan reads it out loud.
            self.left_out_courses_message.show_courses(self._left_out_courses, is_announced=False)
        self._show_list(self._preview_model.rowCount() > 0)
        self._offer_scan(is_first=False, is_next_step=False)
        next_steps = [self.start_btn] if remaining else [self.choose_courses_btn] if is_no_course_chosen else []
        self._show_buttons(*(self._button_of_a_slow_command() or (self.scan_btn,)), *next_steps)
        self._show_ticks()
        if not remaining:
            self._is_full_scan = False

    def _describe_command_in_the_preview(self, has_files: bool) -> str:
        "The news of an earlier run can have started one. Otherwise, what comes after the download."
        if sentence := self._command.describe():
            return sentence
        command = will_run_after_a_download(Session(self.opts, self.config)) if has_files else None
        return self._command.describe_before_the_download(command.short_name) if command is not None else ''

    def _show_that_no_course_is_chosen(self) -> None:
        listed_ids = list(self._plan.scanned_courses.listed_ids)
        not_listed = len(self.config.get_course_ids_not_offered(listed_ids, 'whitelist'))
        self.panel.show_state(
            'circle-alert',
            'warning',
            self.tr('No course is ticked'),
            f'{advise_to_choose_courses()} {describe_courses_not_listed(not_listed)}'.strip(),
        )
        self.empty_state.show_reason(
            'graduation-cap',
            'accent',
            self.tr('Nothing to download'),
            self.tr('Moodle-DL downloads only ticked courses.'),
        )

    def _show_that_no_course_was_scanned(self) -> None:
        if self._left_out_courses:
            details = self.tr('All chosen courses are left out. The message below says why.')
        else:
            details = self.tr('All chosen courses are left out, because Moodle-DL can not read their options.')
        self.panel.show_state('circle-alert', 'warning', self.tr('No course was scanned'), details)
        self.empty_state.show_reason(
            'circle-alert', 'accent', self.tr('Your files on this computer are not changed'), ''
        )

    def _show_list(self, has_files: bool) -> None:
        self._list_area.setCurrentIndex(1 if has_files else 0)
        if has_files:
            is_preview = self._shows_preview
            self.table_view.show_model(self._preview_model if is_preview else self._task_model)
            self.table_view.setAccessibleName(self.tr('Files'))
            self.table_view.setAccessibleDescription(
                self.tr(
                    'Space ticks a file that you want to skip, {} ticks all. Shift+Tab leads to the buttons for the'
                    ' ticked files.'
                ).format(key_text(SELECT_ALL_KEY))
                if is_preview
                else self.tr('Space skips a file while it is downloaded.')
            )
        self.skip_bar.setVisible(has_files and self._shows_preview)

    @staticmethod
    def _count(number: int, one: str, many: str) -> str:
        return one if number == 1 else many.format(number)

    # -------------------------------------------------------------------
    # Scan
    # -------------------------------------------------------------------

    def invalidate(self) -> None:
        """The found files or the result may no longer fit to the settings, so the next on_show() scans again."""
        self._is_outdated = True
        if self._phase == Phase.WAITING_TO_DOWNLOAD:
            self._end_waiting(Phase.PREVIEW)
            self._show_preview()

    def on_show(self) -> None:
        """Called when this page becomes visible."""
        if self._phase == Phase.IDLE:
            self._scan_for_the_user(self._is_full_scan)
        else:
            self.scan_if_outdated()

    def scan_if_outdated(self) -> None:
        if self._is_outdated and self._phase in (Phase.PREVIEW, Phase.STOPPED, Phase.DONE):
            self._scan_for_the_user(self._is_full_scan)

    def scan_after_login(self) -> None:
        """
        The login had expired, and the same user has logged in again. A full scan starts again as one, and files that he
        skipped only this time stay skipped.
        """
        if self._phase in (Phase.PREVIEW, Phase.DOWNLOADING, Phase.NOTIFYING, Phase.DONE):
            # The list before has said it.
            self._has_followed_folder = self._has_followed_moodle = False
        if self._phase in (Phase.WAITING_TO_SCAN, Phase.WAITING_TO_DOWNLOAD):
            # It begins with the new login.
            self.login_needed_message.clear()
        elif self._phase == Phase.DOWNLOADING:
            # It goes on with the old login, so only the file that has begun can still arrive.
            self._is_scan_wanted_after_download = True
        else:
            if self._phase == Phase.SCANNING:
                self._workers.leave()
            self._is_list_replaced = False
            self._scan(self._is_full_scan)
        self.login_message.show_text(self.tr('You are logged in again.'), 'success')

    def _on_full_scan(self) -> None:
        dialog = FullScanDialog(self, self.config, self.opts)
        run_dialog(dialog)
        text, level = dialog.describe_result()
        if dialog.wants_scan:
            self._scan_for_the_user(is_full=True)
        # After the start of the scan, because that clears the message of an earlier cleaning.
        if text:
            self.pages_message.show_text(text, level)
            bring_into_sight(self.pages_message)

    def _scan_for_the_user(self, is_full: bool) -> None:
        "Files that he skipped only this time are found again."
        self.login_message.clear()
        self.pages_message.clear()
        self._skipped_this_time.clear()
        self._is_list_replaced = False
        if self._phase in (Phase.PREVIEW, Phase.DONE):
            self._has_followed_folder = self._has_followed_moodle = False
        self._scan(is_full)

    def _scan(self, is_full: bool, follows_the_command: bool = False) -> None:
        """
        @param is_full: The full sync of the core, for this one scan
        @param follows_the_command: The user has not seen yet why the command of the last run has failed.
        """
        if self._is_asking_about_move:
            # The answer starts it.
            return
        self._is_outdated = False
        self.login_needed_message.clear()
        self.browser_message.clear()
        self.skip_message.clear()
        self._withdraw(self.unencrypted_message)
        self._withdraw(self.left_out_courses_message)
        self._left_out_courses = []
        if not follows_the_command:
            self._withdraw(self.command_message)
        self._command.forget_result()
        self.update_message.withdraw()
        self._is_full_scan = is_full
        self._has_skipped_files = False
        self._preview_model.set_data([], [])
        self._task_model.set_tasks([])
        self._time_since_scan_start.start()
        if self._workers.is_running:
            # A result that still arrives would end the wait, and no scan would follow.
            self._drop_scan()
            self._phase = Phase.WAITING_FOR_THE_LAST_RUN
            self._show_waiting_for_the_last_run()
            return

        try:
            self._load_config()
        except ConfigHelper.NoConfigError as error:
            self._on_scan_failed(error)
            return
        if self._has_to_wait(Phase.WAITING_TO_SCAN):
            return

        self._phase = Phase.SCANNING
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self._show_scanning()
        self._run_worker = FetchWorker(
            self.config,
            replace(self.opts, full_sync=is_full),
            self._accepted_move,
            self.keeps_old_paths,
        )
        self._workers.start(
            self._run_worker,
            {
                'command_started': self._command.start,
                'command_ended': self._on_command_ended,
                'moved_folder_followed': self._on_moved_folder_followed,
                'moved_moodle_found': self._show_moving_to_new_address,
                'moved_moodle_followed': self._on_moved_moodle_followed,
                'move_is_unclear': self._on_move_unclear,
                'fetch_finished': self._on_fetch_finished,
                'folder_is_busy': lambda error: self._wait(Phase.WAITING_TO_SCAN, error),
                'login_needed': self._on_login_needed,
                'run_failed': self._on_scan_run_failed,
                'error_occurred': lambda text: self._on_scan_failed(RuntimeError(text)),
            },
        )

    def _drop_scan(self) -> None:
        "The database can already have the new folder or address, and the command can run for an hour."
        self._workers.drop(still_heard=('moved_folder_followed', 'moved_moodle_followed', *_SIGNALS_OF_THE_COMMAND))

    def _is_second_click(self) -> bool:
        "Of a double click that started the scan: a button that stops it now stands in the same place."
        return not self._time_since_scan_start.hasExpired(QApplication.doubleClickInterval())

    def _on_stop_scan(self) -> None:
        "The page does not wait for the end of the worker, because a Moodle that does not answer can hold it up."
        if self._phase == Phase.SCANNING and not self._is_second_click():
            self._workers.leave()
            self._end_scan()

    def _end_scan(self) -> None:
        self._drop_scan()
        self.unsetCursor()
        self._phase = Phase.STOPPED
        self._show_stopped_scan()
        self._is_full_scan = False

    def _load_config(self) -> bool:
        "@return: Whether another program or somebody by hand has changed it"
        has_changed = Session(self.opts, self.config).load_config()
        set_log_verbosity(self.opts)
        return has_changed

    def _is_config_still_the_one_of_the_scan(self) -> bool:
        try:
            return not self._load_config()
        except ConfigHelper.NoConfigError:
            # The scan reports it.
            return False

    def _on_last_run_ended(self) -> None:
        if self._phase in (Phase.WAITING_FOR_THE_LAST_RUN, Phase.WAITING_TO_SCAN):
            self._scan(self._is_full_scan, follows_the_command=True)
        elif self._phase == Phase.WAITING_TO_DOWNLOAD and not self._is_menu_open:
            self._on_start_download()

    def _on_fetch_finished(self, courses, plan) -> None:
        """Scan complete: populate the preview table."""
        self._accepted_move = None
        self._reported_failure = None
        self._plan = plan
        self._report_left_out_courses(plan)
        self.unsetCursor()
        if self._is_outdated:
            self._scan(self._is_full_scan)
            return
        self._phase = Phase.PREVIEW
        self._left_out_courses = find_courses_for_the_hint(plan.database, plan.scanned_courses)
        self._preview_model.set_data(courses, self.config.get_always_skip_files())
        self._skip_again()
        self._show_preview()
        self._report_state(self.panel.details.text())
        if self.left_out_courses_message.isVisible():
            announce(self, self.left_out_courses_message.text())

    def _on_moved_folder_followed(self) -> None:
        self._has_followed_folder = True

    def _on_moved_moodle_followed(self, has_changed: bool) -> None:
        self._has_followed_moodle = self._has_followed_moodle or has_changed
        if self._phase == Phase.SCANNING:
            self._show_scanning()

    def _on_move_unclear(self, move: Move) -> None:
        self.unsetCursor()
        self._phase = Phase.IDLE
        self._show_idle()
        self._accepted_move = None
        self._is_asking_about_move = True
        try:
            answer = ask_about_move(self, move)
        finally:
            self._is_asking_about_move = False
        if answer is MoveAnswer.USE_FILES_HERE:
            self._accepted_move = move
        elif answer is MoveAnswer.NOT_NOW:
            if not move.can_wait:
                self._is_full_scan = False
                return
            self.keeps_old_paths = True
        self._scan(self._is_full_scan)

    def _on_scan_failed(self, error: BaseException) -> None:
        self.unsetCursor()
        self._phase = Phase.IDLE
        self._show_scan_error(error, self._is_full_scan)
        self._is_full_scan = False

    def _on_scan_run_failed(self, error: BaseException) -> None:
        self._on_scan_failed(error)
        self._report(error)

    def _on_download_run_failed(self, error: BaseException) -> None:
        self._on_download_error(describe_failed_run(error))
        self._report(error)

    def _report(self, error: BaseException) -> None:
        kind = classify_failed_run(error)
        if kind is not self._reported_failure:
            self._reports.start(ReportWorker(self.config, error), {})
        self._reported_failure = kind

    def _report_left_out_courses(self, plan: SyncPlan) -> None:
        # A second one would send the same again. What it can not tell comes after the next scan.
        if not self._reports_of_left_out_courses.is_running and plan.scanned_courses.left_out:
            self._reports_of_left_out_courses.start(LeftOutCoursesWorker(self.config, plan), {})

    def _on_open_moodle(self) -> None:
        self._open_in_the_browser(self.config.get_moodle_URL().url_for_links)

    def _on_open_folder(self) -> None:
        folder = str(Path(self.config.config_path).absolute().parent)
        if open_link(QUrl.fromLocalFile(folder).toString()):
            self.browser_message.clear()
        else:
            self.browser_message.show_text(
                self.tr('The folder did not open. Open it yourself: {}').format(folder), 'error'
            )
            bring_into_sight(self.browser_message)

    def _open_course(self, course_id: int) -> None:
        self._open_in_the_browser(f'{self.config.get_moodle_URL().url_for_links}course/view.php?id={course_id}')

    def _open_in_the_browser(self, address: str) -> None:
        if open_link(address):
            self.browser_message.clear()
        else:
            self.browser_message.show_text(
                self.tr('Your browser did not open. Open this address yourself: {}').format(address), 'error'
            )
            bring_into_sight(self.browser_message)

    def _on_login_needed(self, reason: LoginNeededError) -> None:
        "Of a scan, or of a download whose result is shown next"
        had_focus = self.window().focusWidget() in (self.panel, *self._run_buttons)
        self.login_message.clear()
        if self._phase == Phase.SCANNING:
            self.unsetCursor()
            self._phase = Phase.IDLE
            self._show_scan_without_login()
            self.login_needed_message.show_before_a_scan(reason)
            if not isinstance(reason, LoggedOutError):
                # Somebody has logged out on purpose.
                self._report(reason)
        else:
            self.login_needed_message.show_after_a_download(reason)
            # Its worker sends it after the news.
            self._reported_failure = classify_failed_run(reason)
        if had_focus:
            self.login_needed_message.new_login_btn.setFocus()

    def _stop_showing_left_out_courses(self) -> None:
        close_the_hint(self._plan.database, self._left_out_courses)
        self._left_out_courses = []
        self.left_out_courses_message.clear()
        [*_, last_button] = [run_button for run_button in self._run_buttons if not run_button.isHidden()]
        last_button.setFocus()

    def _skip_again(self) -> None:
        "The user did not ask for a scan because of another run, so it does not undo what he has skipped."
        rows = [
            row
            for row, (course, file) in enumerate(self._preview_model.entries())
            if identify(course, file) in self._skipped_this_time
        ]
        if rows:
            self._has_skipped_files = True
            self._preview_model.remove_rows(rows)

    # -------------------------------------------------------------------
    # Waiting for a run of another program or window
    # -------------------------------------------------------------------

    def _has_to_wait(self, phase: Phase) -> bool:
        "Shows it before anything else is shown. The worker looks again, and its lock is the one that counts."
        try:
            check_that_no_run_is_going_on(Session(self.opts, self.config))
        except RunLockedError as error:
            if self._workers.is_running:
                self._wait_for_the_own_worker()
            else:
                self._wait(phase, error)
            return True
        except OSError:
            # The worker reports it.
            pass
        return False

    def _wait_for_the_own_worker(self) -> None:
        "Only a download, because a scan never starts before the last worker has ended."
        self._phase = Phase.WAITING_TO_DOWNLOAD
        self._waits_for_itself = True
        self._show_waiting_for_the_own_worker()
        self._report_state(self.panel.details.text(), keeps_place_in_the_list=True)

    def _show_waiting_for_the_own_worker(self) -> None:
        self.panel.show_state(
            'clock',
            'accent',
            self.tr('The last run is still ending...'),
            self._command.describe_wait_for_a_download(),
        )
        self._show_buttons(*self._button_of_a_slow_command(), self.stop_waiting_btn)

    def _wait(self, phase: Phase, error: RunLockedError) -> None:
        self.unsetCursor()
        # It can be busy again after the wait. Then nothing new is to be said.
        is_new = self._phase != phase or self._waits_for_itself
        self._phase = phase
        self._waits_for_itself = False
        if is_new:
            self._show_waiting(doubt_about_the_other_run(error), can_go_on=error.leftover is not None)
        # Its end is the news, see _on_last_run_ended().
        self._workers.start(WaitWorker(self.config, self.opts), {})

    @property
    def _is_waiting_for_another_run(self) -> bool:
        return self._phase in (Phase.WAITING_TO_SCAN, Phase.WAITING_TO_DOWNLOAD)

    def _end_waiting(self, phase: Phase) -> None:
        if self._waits_for_itself:
            # It goes on with the news and the command.
            self._workers.drop(still_heard=_SIGNALS_OF_THE_COMMAND)
            self._waits_for_itself = False
        else:
            self._workers.leave()
            self._workers.drop()
        self._phase = phase

    def _on_go_on_anyway(self) -> None:
        session = Session(self.opts, self.config)
        try:
            is_wanted = make_folder_free(self, session, self.tr('Keep waiting'), self._workers.ended)
        except CanNotGoOnError as error:
            if self._is_waiting_for_another_run:
                self._show_waiting(str(error), can_go_on=True)
                self.go_on_btn.setFocus()
            return
        # Otherwise the wait has ended by itself during the question.
        if is_wanted and self._is_waiting_for_another_run:
            # The page looks again as soon as nobody waits any more.
            self._workers.leave()

    def _on_stop_waiting(self) -> None:
        if self._phase == Phase.WAITING_TO_DOWNLOAD:
            self._end_waiting(Phase.PREVIEW)
            self._show_preview()
        elif self._is_second_click():
            return
        elif self._phase == Phase.WAITING_FOR_THE_LAST_RUN:
            self._end_scan()
            return
        else:
            self._end_waiting(Phase.IDLE)
            self._is_full_scan = False
            self._show_idle()
        self._report_state(keeps_place_in_the_list=True)

    # -------------------------------------------------------------------
    # Download
    # -------------------------------------------------------------------

    def _on_start_download(self) -> None:
        """User clicked Start Download: download the remaining files."""
        remaining_courses = self._preview_model.get_remaining_courses()
        if not remaining_courses or self._has_to_wait(Phase.WAITING_TO_DOWNLOAD):
            return
        self._waits_for_itself = False
        if self._is_outdated or not self._is_config_still_the_one_of_the_scan():
            self._is_list_replaced = True
            self._scan(self._is_full_scan)
            return

        self._phase = Phase.DOWNLOADING
        self._withdraw(self.left_out_courses_message)
        self._command.forget_result()
        self.browser_message.clear()
        self.skip_message.clear()
        self._is_cancelled = False
        self._is_scan_wanted_after_download = False
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self._task_model.set_tasks([])
        self.panel.show_state('download', 'accent', self.tr('The download starts...'), '')
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self._show_list(True)
        self._show_buttons(self.cancel_btn)

        self._download_worker = DownloadWorker(self.config, self.opts, replace(self._plan, courses=remaining_courses))
        self._run_worker = self._download_worker
        self._workers.start(
            self._download_worker,
            {
                'command_started': self._command.start,
                'command_ended': self._on_command_ended,
                'download_started': self._on_download_started,
                'download_finished': self._on_download_finished,
                'login_needed': self._on_login_needed,
                'notify_finished': self._on_notify_done,
                'folder_is_busy': lambda error: self._wait(Phase.WAITING_TO_DOWNLOAD, error),
                'plan_outdated': self._on_plan_outdated,
                'run_failed': self._on_download_run_failed,
                'error_occurred': self._on_download_error,
            },
        )

    def _on_plan_outdated(self) -> None:
        self._is_list_replaced = True
        # The scan starts when the worker has ended, which is a matter of milliseconds.
        self._phase = Phase.WAITING_FOR_THE_LAST_RUN

    def _on_download_started(self, download_service) -> None:
        self._is_full_scan = False
        self._is_list_replaced = False
        self._download_service = download_service
        self._task_model.set_tasks(download_service.all_tasks)
        self._poll_status()
        self._report_state()
        self._poll_timer.start()

    def _on_download_finished(self, failed: list) -> None:
        self._poll_timer.stop()
        self._show_end_of_the_run_in_the_list()
        self._phase = Phase.NOTIFYING
        if not self._is_scan_wanted_after_download:
            self._show_result()
        self._download_service = None
        if failed:
            self._show_failed_files(failed)
        if self._is_scan_wanted_after_download:
            self._scan(is_full=False)

    def _show_end_of_the_run_in_the_list(self) -> None:
        self._task_model.end_run()
        # It has fewer columns now.
        self.table_view.show_model(self._task_model)

    def _show_result(self, is_announced: bool = True) -> None:
        icon, color_role, headline, details = self._task_model.describe_result(
            self._is_cancelled,
            self.opts.without_downloading_files,
            can_scan_help=self.login_needed_message.isHidden(),
        )
        about_the_command = self._command.describe()
        if about_the_command:
            details += ' ' + about_the_command
        if self._task_model.has_videos_of_other_websites() and is_ffmpeg_missing(
            self.config.get_valid_yt_dlp_options()
        ):
            details += ' ' + self.tr(
                'ffmpeg is missing, so videos can have a lower quality. More under Courses, What to download.'
            )
        if self._phase == Phase.NOTIFYING and not about_the_command:
            details += ' ' + self.tr('The notifications are sent...')
        self.panel.show_state(icon, color_role, headline, details)
        # After a cancel, the bar stays where it was.
        if not self._is_cancelled:
            self.progress_bar.setValue(100)
        self._show_buttons(*self._button_of_a_slow_command())
        if self._phase == Phase.NOTIFYING and is_announced:
            self._report_state(details)

    def _show_failed_files(self, failed: list[str]) -> None:
        advice = ''
        if self.login_needed_message.isHidden() and not self._is_scan_wanted_after_download:
            advice = advise_after_failures(self._task_model.kinds_of_failures())
        tell(
            self,
            self._count(
                len(failed), self.tr('1 file could not be downloaded'), self.tr('{} files could not be downloaded')
            ),
            advice,
            details='\n\n'.join(failed),
        )

    def _on_notify_done(self) -> None:
        """Called after post-download notifications complete (or fail)."""
        self._phase = Phase.DONE
        self.unsetCursor()
        self._show_result()
        failures = self._task_model.kinds_of_failures()
        is_scan_worth_it = self._is_cancelled or (
            is_scan_worth_it_after(failures) if failures else self.panel.progress_bar.property('kind') != 'success'
        )
        self._offer_scan(is_first=False, is_next_step=is_scan_worth_it and self.login_needed_message.isHidden())
        self._show_buttons(self.scan_btn)
        if not self._is_cancelled:
            if self.login_needed_message.isHidden():
                self.unencrypted_message.offer(
                    self._task_model.servers_to_allow(), self.config.get_moodle_URL().url_for_links
                )
            self.update_message.offer(self._task_model.count_failed_videos())
            self._leave_main_button_to_the_restart()

    # -------------------------------------------------------------------
    # The command of the user after a download, or after the news of an earlier run
    # -------------------------------------------------------------------

    def _on_command_got_slow(self) -> None:
        self._show_state_of_the_command()
        announce(self, self.panel.details.text() if self._is_waiting_for_the_own_run else self._command.describe())

    def _on_command_ended(self, result: CommandResult) -> None:
        was_shown_as_running = self._command.is_shown_as_running
        self._command.end(result)
        self._show_state_of_the_command()
        if result.failure is not None:
            self.command_message.show_failure(result.failure)
            return
        self._withdraw(self.command_message)
        if was_shown_as_running:
            announce(self, self._command.describe())

    @property
    def _is_waiting_for_the_own_run(self) -> bool:
        return self._phase == Phase.WAITING_FOR_THE_LAST_RUN or self._waits_for_itself

    def _show_state_of_the_command(self) -> None:
        if self._phase == Phase.NOTIFYING:
            self._show_result(is_announced=False)
        elif self._phase == Phase.PREVIEW:
            self._show_preview()
        elif self._phase == Phase.WAITING_FOR_THE_LAST_RUN:
            self._show_waiting_for_the_last_run(is_announced=False)
        elif self._waits_for_itself:
            self._show_waiting_for_the_own_worker()

    def _on_stop_command(self) -> None:
        if not self._command.is_shown_as_running or self._command.is_stopping:
            return
        self._command.is_stopping = True
        self._run_worker.stop_command()
        if self.stop_command_btn.hasFocus():
            # Qt would give it to any other widget.
            self.panel.setFocus()
        self._show_whether_the_command_is_stopping()

    def _ask_to_allow_servers(self, servers: list[str]) -> None:
        servers = list(dict.fromkeys([*servers, *self.config.get_servers_of_a_damaged_list()]))
        if len(servers) == 1:
            how_long = self.tr(
                'This also holds for runs in the background, wherever your computer is then, until you remove the'
                ' server in the settings. Other servers stay refused.'
            )
        else:
            how_long = self.tr(
                'This also holds for runs in the background, wherever your computer is then, until you remove the'
                ' servers in the settings. Other servers stay refused.'
            )
        named_servers = join_first_names(servers, follows_a_preposition=True)
        if not confirm(
            self,
            self.tr('Send the key to your account without encryption?'),
            self.tr(
                'Moodle-DL then loads the files from {}. Others in the same network, for example in an open Wi-Fi, can'
                ' read the key. With it they can see your courses, grades and messages, and act in your name. They'
                ' could also replace the files.'
            ).format(named_servers)
            + '\n\n'
            + how_long,
            action=self.tr('Allow and scan again'),
            keep=self.tr('Do not allow'),
            is_dangerous=True,
            details='' if named_servers == ', '.join(servers) else '\n'.join(servers),
        ):
            return
        try:
            self.config.allow_servers_without_encryption(servers)
        except OSError as error:
            self.unencrypted_message.show_failed_save(error)
            return
        self._scan_for_the_user(is_full=False)

    def _withdraw(self, message: Message) -> None:
        focused = self.window().focusWidget()
        if focused is not None and message.isAncestorOf(focused):
            # Hands the focus on like a button of the panel, see _show_buttons().
            self.panel.setFocus()
        message.clear()

    def _leave_main_button_to_the_restart(self) -> None:
        "A scan before the restart would still use the old part for videos."
        if self._phase is Phase.DONE and not self.update_message.buttons.restart_btn.isHidden():
            self._offer_scan(is_first=False, is_next_step=False)

    def _on_download_error(self, error_msg: str) -> None:
        self._poll_timer.stop()
        self.unsetCursor()
        self._download_service = None
        self._is_full_scan = False
        self._phase = Phase.DONE
        self._show_end_of_the_run_in_the_list()
        self.panel.show_state('circle-alert', 'error', self.tr('The download stopped with an error'), error_msg)
        self.progress_bar.hide()
        self._offer_scan(is_first=False, is_next_step=True)
        self._show_buttons(self.scan_btn)
        self._report_state(error_msg)

    def _poll_status(self) -> None:
        """Update UI from download status."""
        if self._download_service is None:
            return
        status = self._download_service.status
        finished_files = status.files_downloaded + status.files_failed + status.files_not_available
        if status.bytes_to_download > 0:
            percent = status.bytes_downloaded * 100 // status.bytes_to_download
        else:
            percent = finished_files * 100 // max(1, status.files_to_download)
        percent = max(0, min(100, int(percent)))
        self.progress_bar.setValue(percent)
        if self._is_cancelled:
            headline = self.tr('Cancelling...')
        else:
            headline = self.tr('Downloading, {} of {} files done').format(finished_files, status.files_to_download)
        self.panel.show_state(
            'download',
            'accent',
            headline,
            self.tr('{} of {} ({} %), {} failed').format(
                size_text(usable_size(status.bytes_downloaded)),
                size_text(usable_size(status.bytes_to_download)),
                percent,
                status.files_failed,
            ),
        )
        self._task_model.refresh()

    # -------------------------------------------------------------------
    # Skip / Always-skip handlers
    # -------------------------------------------------------------------

    def _on_row_action(self, row: int) -> None:
        if self._shows_preview:
            self._remove_always_skip_entries({row})
        elif self._phase == Phase.DOWNLOADING and self._task_model.skip(row):
            logging.info('Skip requested for file %d', row)

    def _entries_of(self, rows) -> list[tuple[Course, File]]:
        return [self._preview_model.get_entry(row) for row in rows]

    def _show_that_nothing_is_skipped(self, error: sqlite3.Error | OSError, number_of_files: int) -> None:
        if self._phase == Phase.WAITING_TO_DOWNLOAD:
            # Otherwise they would be downloaded by themselves.
            self._end_waiting(Phase.PREVIEW)
            self._show_preview()
        self._show_failed_skip(
            error,
            self._count(number_of_files, self.tr('The file is not skipped.'), self.tr('The {} files are not skipped.')),
        )

    def _show_failed_skip(self, error: sqlite3.Error | OSError, consequence: str) -> None:
        "Below the buttons, and not in the panel, because the run is still the same."
        logging.error('What is skipped could not be changed: %s', describe_error(error))
        if isinstance(error, OSError):
            self.skip_message.show_failed_save(error, consequence)
        else:
            advice = self.tr('The database could not be written: {}. Try it once more in a moment.').format(error)
            self.skip_message.show_text(f'{consequence} {advice}', 'error')
        focused = self.window().focusWidget()
        bring_into_sight(self.skip_message, focused if focused is not None and self.isAncestorOf(focused) else None)
        # The list has less room as soon as the message has its place.
        call_later(self.table_view, self._keep_current_row_in_sight)

    def _keep_current_row_in_sight(self) -> None:
        if self.table_view.currentIndex().isValid():
            self.table_view.scrollTo(self.table_view.currentIndex())

    def _skip_entries(self, rows) -> None:
        """Remove given rows from preview (one-time skip)."""
        entries = self._entries_of(rows)
        try:
            skip_this_time(self._plan, entries)
        except sqlite3.Error as error:
            self._show_that_nothing_is_skipped(error, len(entries))
            return
        self.skip_message.clear()
        self._has_skipped_files = True
        self._skipped_this_time.update(identify(course, file) for course, file in entries)
        self._preview_model.remove_rows(rows)
        self._show_preview()

    def _always_skip_entries(self, rows) -> None:
        """Mark rows as always-skipped (greyed-out + strikethrough), persist to config."""
        rows = {r for r in rows if not self._preview_model.is_always_skipped(r)}
        if not rows:
            return
        try:
            always_skip(Session(self.opts, self.config), self._plan, self._entries_of(rows))
        except (sqlite3.Error, OSError) as error:
            self._show_that_nothing_is_skipped(error, len(rows))
            return
        self.skip_message.clear()
        self._preview_model.mark_always_skipped(rows)
        self._show_preview()

    def _remove_always_skip_entries(self, rows) -> None:
        """Restore rows from always-skipped state, update config."""
        rows = {r for r in rows if self._preview_model.is_always_skipped(r)}
        if not rows:
            return
        try:
            stop_skipping(Session(self.opts, self.config), self._entries_of(rows))
        except OSError as error:
            self._show_failed_skip(
                error,
                self._count(
                    len(rows),
                    self.tr('The file is still always skipped.'),
                    self.tr('The {} files are still always skipped.'),
                ),
            )
            return
        self.skip_message.clear()
        self._preview_model.unmark_always_skipped(rows)
        self._show_preview()

    def _on_table_context_menu(self, pos) -> None:
        if not self._shows_preview:
            return
        selected = self._preview_model.selected_rows()
        index = self.table_view.indexAt(pos)
        if not selected and index.isValid():
            selected = {index.row()}
        if not selected:
            return

        any_always = any(self._preview_model.is_always_skipped(r) for r in selected)
        any_normal = any(not self._preview_model.is_always_skipped(r) for r in selected)
        menu = QMenu(self.table_view)

        if any_normal:
            normal_rows = {r for r in selected if not self._preview_model.is_always_skipped(r)}
            n = len(normal_rows)
            skip_action = QAction(
                self.tr('Skip this time ({})').format(n) if n > 1 else self.tr('Skip this time'), menu
            )
            skip_action.triggered.connect(lambda checked=False, rows=normal_rows: self._skip_entries(rows))
            menu.addAction(skip_action)

            always_action = QAction(self.tr('Always skip ({})').format(n) if n > 1 else self.tr('Always skip'), menu)
            always_action.triggered.connect(lambda checked=False, rows=normal_rows: self._always_skip_entries(rows))
            menu.addAction(always_action)

        if any_always:
            skipped_rows = {r for r in selected if self._preview_model.is_always_skipped(r)}
            n = len(skipped_rows)
            restore_action = QAction(
                self.tr('Stop skipping ({})').format(n) if n > 1 else self.tr('Stop skipping'), menu
            )
            restore_action.triggered.connect(
                lambda checked=False, rows=skipped_rows: self._remove_always_skip_entries(rows)
            )
            menu.addAction(restore_action)

        self._is_menu_open = True
        menu.exec(self.table_view.viewport().mapToGlobal(pos))
        self._is_menu_open = False
        if not self._workers.is_running:
            self._on_last_run_ended()

    def _show_ticks(self) -> None:
        had_focus = self.skip_bar.skip_btn.hasFocus() or self.skip_bar.always_skip_btn.hasFocus()
        ticked = len(self._preview_model.selected_rows())
        ids_of_moves = {id(file) for file in self._plan.files_to_move} if self._plan else set()
        moved = sum(id(file) in ids_of_moves for _, file in self._preview_model.entries())
        self.skip_bar.show_counts(
            ticked, len(self._preview_model.always_skipped_rows()), moved, self._preview_model.rowCount()
        )
        if had_focus and not ticked:
            (self.table_view if self.table_view.isVisible() else self.scan_btn).setFocus()

    # -------------------------------------------------------------------
    # Cancel
    # -------------------------------------------------------------------

    def _on_cancel_all(self) -> None:
        """Cancel all downloads after user confirmation."""
        if not confirm(
            self,
            self.tr('Cancel all downloads?'),
            self.tr('Files that are done stay. The next scan finds the others again.'),
            action=self.tr('Cancel all'),
            icon='x',
            keep=self.tr('Keep downloading'),
            is_dangerous=True,
        ):
            return
        # The download can have ended while the question was open.
        if self._phase == Phase.DOWNLOADING:
            self._is_cancelled = True
            self._show_buttons()
            self._download_worker.request_cancel()
            self._poll_status()

    def stop_work(self) -> None:
        "The window closes or the user logs out. Everything ends as soon as possible, without waiting for it."
        self._workers.leave()
        self._reports.leave()
        self._reports_of_left_out_courses.leave()

    def log_out(self) -> None:
        "The next login can belong to somebody else, so nothing of this one stays on the page."
        self.stop_work()
        self._workers.drop()
        self._command.reset()
        self._withdraw(self.command_message)
        self._poll_timer.stop()
        self._download_service = None
        self._task_model.set_tasks([])
        self._reset_to_idle()

    def _reset_to_idle(self) -> None:
        self._phase = Phase.IDLE
        self._is_outdated = False
        self._is_full_scan = False
        self.unsetCursor()
        self._plan = None
        self._skipped_this_time.clear()
        self._is_list_replaced = False
        self._has_followed_folder = self._has_followed_moodle = False
        self._accepted_move = None
        self._preview_model.set_data([], [])
        self._reported_failure = None
        self.login_message.clear()
        self.login_needed_message.clear()
        self.browser_message.clear()
        self.skip_message.clear()
        self._withdraw(self.unencrypted_message)
        self._withdraw(self.left_out_courses_message)
        self._left_out_courses = []
        self.update_message.withdraw()
        self._show_idle()
