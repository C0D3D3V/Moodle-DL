import logging
from collections import Counter
from dataclasses import replace
from enum import Enum, auto

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QMenu, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.gui.accessibility import announce, prefers_reduced_motion
from moodle_dl.gui.dialogs.confirm import confirm, tell
from moodle_dl.gui.i18n import size_text
from moodle_dl.gui.icon_loader import set_icon
from moodle_dl.gui.pages.download_models import Outcome, PreviewTableModel, TaskTableModel, usable_size
from moodle_dl.gui.theme import ICON_IN_A_BAR, SPACE, SPACE_LARGE, set_kind
from moodle_dl.gui.widgets.empty_state import EmptyState
from moodle_dl.gui.widgets.file_table import FileTable
from moodle_dl.gui.widgets.forms import button, text_label
from moodle_dl.gui.widgets.run_panel import RunPanel, TextWithButtons
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import DownloadWorker, FetchWorker, NotifyWorker
from moodle_dl.moodle.always_skip import always_skip_key, always_skip_key_without_type


class Phase(Enum):
    """
    What the page does. A run is over only with DONE. A scan waits until the last run has ended, because both use the
    database and the folders.
    """

    IDLE = auto()
    WAITING_FOR_THE_LAST_RUN = auto()
    SCANNING = auto()
    PREVIEW = auto()
    DOWNLOADING = auto()
    NOTIFYING = auto()
    DONE = auto()


SCAN_KEY = 'F5'
START_KEY = 'Ctrl+D'


def _key_text(key: str) -> str:
    return QKeySequence(key).toString(QKeySequence.SequenceFormat.NativeText)


class DownloadPage(QWidget):
    def __init__(self, config: ConfigHelper, opts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self._phase = Phase.IDLE
        # The found files or the result no longer fit to the settings.
        self._is_outdated = False
        # The extent of the running scan, and of the next one that starts by itself.
        self._is_full_scan = opts.full_sync
        self._workers = WorkerSlot(self)
        self._workers.ended.connect(self._on_last_run_ended)
        self._download_worker = None
        self._download_service = None
        self._is_cancelled = False
        self._has_skipped_files = False
        self._fetched_database = None
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(500)
        self._poll_timer.timeout.connect(self._poll_status)

        self._setup_ui()
        self._setup_shortcuts()
        self._show_idle()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE)
        header = QHBoxLayout()
        header.addWidget(text_label(self.tr('Download'), 'title'), 1)
        shortcuts = text_label(self.tr('F5 scans, {} starts the download').format(_key_text(START_KEY)), 'help')
        shortcuts.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(shortcuts, 1)
        layout.addLayout(header)

        self.panel = RunPanel()
        self.panel.setObjectName('run_panel')
        self.stats_label = self.panel.details
        self.progress_bar = self.panel.progress_bar
        self.cancel_btn = button('cancel_download', self.tr('Cancel all'), 'x')
        self.cancel_btn.clicked.connect(self._on_cancel_all)
        self.scan_btn = button('scan', self.tr('Scan Moodle'), 'search')
        self.scan_btn.clicked.connect(lambda: self._scan(is_full=False))
        self.start_btn = button('start_download', self.tr('Start download'), 'download', 'primary')
        self.start_btn.clicked.connect(self._on_start_download)
        for run_button in (self.cancel_btn, self.scan_btn, self.start_btn):
            self.panel.add_button(run_button)
        layout.addWidget(self.panel)

        self.skip_bar = TextWithButtons(ICON_IN_A_BAR)
        set_kind(self.skip_bar, 'selection')
        self.skip_bar.set_icon('list-checks', 'ink')
        self.skip_hint = text_label('')
        self.skip_bar.texts.addWidget(self.skip_hint)
        self.skip_selected_btn = button('skip_ticked_files', self.tr('Skip this time'), 'skip-forward')
        self.skip_selected_btn.clicked.connect(self._on_skip_selected)
        self.always_skip_selected_btn = button('always_skip_ticked_files', self.tr('Always skip'), 'ban')
        self.always_skip_selected_btn.clicked.connect(self._on_always_skip_selected)
        for skip_button, explanation in (
            (self.skip_selected_btn, self.tr('The next scan shows the file again.')),
            (
                self.always_skip_selected_btn,
                self.tr('No scan downloads the file, until you press the arrow in front of it.'),
            ),
        ):
            skip_button.setToolTip(explanation)
            skip_button.setAccessibleDescription(explanation)
            self.skip_bar.add_button(skip_button)
        layout.addWidget(self.skip_bar)

        self._preview_model = PreviewTableModel()
        self._task_model = TaskTableModel()
        self.table_view = FileTable()
        self.table_view.setObjectName('files')
        self.table_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table_view.customContextMenuRequested.connect(self._on_table_context_menu)
        self.table_view.row_action_requested.connect(self._on_row_action)
        self._preview_model.dataChanged.connect(self._update_skip_buttons_enabled)
        self._preview_model.modelReset.connect(self._update_skip_buttons_enabled)
        self.empty_state = EmptyState()
        self._list_area = QStackedWidget()
        self._list_area.addWidget(self.empty_state)
        self._list_area.addWidget(self.table_view)
        layout.addWidget(self._list_area, 1)
        layout.addWidget(self._build_full_scan_bar())

    def _build_full_scan_bar(self) -> TextWithButtons:
        self.full_scan_bar = TextWithButtons(ICON_IN_A_BAR)
        set_kind(self.full_scan_bar, 'card')
        self.full_scan_bar.set_icon('history', 'muted')
        self.full_scan_hint = text_label('', 'help')
        self.full_scan_bar.texts.addWidget(self.full_scan_hint)
        self.full_scan_btn = button('full_scan', self.tr('Full scan'), 'refresh-cw')
        self.full_scan_btn.clicked.connect(lambda: self._scan(is_full=True))
        self.full_scan_bar.add_button(self.full_scan_btn)
        return self.full_scan_bar

    def _setup_shortcuts(self) -> None:
        for key, target in ((SCAN_KEY, self.scan_btn), (START_KEY, self.start_btn)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(lambda target=target: target.isVisible() and target.click())
            target.setToolTip(_key_text(key))

    # -------------------------------------------------------------------
    # What the page shows in each state
    # -------------------------------------------------------------------

    def _show_buttons(self, *buttons: QPushButton) -> None:
        "Only the actions that make sense now. The last one is the next step of the user, and takes over the focus."
        run_buttons = (self.cancel_btn, self.scan_btn, self.start_btn)
        had_focus = any(widget.hasFocus() for widget in (self.panel, self.full_scan_btn, *run_buttons))
        for run_button in run_buttons:
            run_button.setVisible(run_button in buttons)
            run_button.setEnabled(run_button in buttons)
        self.full_scan_bar.setVisible(self.scan_btn in buttons)
        self._update_full_scan_hint()
        if had_focus:
            # Without a button the panel keeps the focus, so that the keyboard goes on from here.
            (buttons[-1] if buttons else self.panel).setFocus()

    def _update_full_scan_hint(self) -> None:
        switched_off = self.config.switched_off_parts_of_a_full_sync()
        if switched_off == {'forums', 'calendars'}:
            hint = self.tr(
                'Forums and calendars are switched off, so there is nothing to read again. You find them under Courses.'
            )
        else:
            hint = {
                frozenset(): self.tr('Reads all forums and calendars again, also what is old.'),
                frozenset({'calendars'}): self.tr(
                    'Reads all forums again, also old posts. Calendars are switched off.'
                ),
                frozenset({'forums'}): self.tr('Reads all calendars again, also old events. Forums are switched off.'),
            }[frozenset(switched_off)]
            hint += ' ' + self.tr(
                'Useful once after an update, can take some minutes. Submissions and lessons are left out.'
            )
        self.full_scan_hint.setText(hint)
        self.full_scan_btn.setAccessibleDescription(hint)
        self.full_scan_btn.setEnabled(switched_off != {'forums', 'calendars'})

    def _name_scan_button(self, text: str, is_next_step: bool) -> None:
        self.scan_btn.setText(text)
        set_kind(self.scan_btn, 'primary' if is_next_step else '')
        set_icon(self.scan_btn, 'search', 'on_accent' if is_next_step else 'ink')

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
        self._name_scan_button(self.tr('Scan Moodle'), is_next_step=True)
        self._show_buttons(self.scan_btn)

    def _show_scanning(self) -> None:
        self.panel.show_state(
            'loader-circle',
            'accent',
            self.tr('The full scan is running...') if self._is_full_scan else self.tr('Looking for new files...'),
            self.tr('This can take some minutes if your forums have many posts.')
            if self._is_full_scan
            else self.tr('This can take a minute if you have many courses.'),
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
        self._show_buttons()
        announce(self, self.panel.headline.text())

    def _show_waiting_for_the_last_run(self) -> None:
        self.panel.show_state(
            'clock',
            'accent',
            self.tr('The last run is still ending...'),
            self.tr('The scan starts by itself after that.'),
        )
        self.empty_state.show_reason(
            'clock', 'accent', self.tr('One moment'), self.tr('Two runs at the same time could save a file twice.')
        )
        self._show_list(False)
        self.progress_bar.hide()
        self._show_buttons()

    def _show_scan_error(self, error_msg: str) -> None:
        self.panel.show_state(
            'circle-alert',
            'error',
            self.tr('The scan did not work'),
            self.tr('Check your internet connection and scan again. If it keeps happening, log out and log in again.'),
        )
        self.empty_state.show_reason(
            'circle-alert', 'error', self.tr('Your files on this computer are not changed'), error_msg
        )
        self._show_list(False)
        self.progress_bar.hide()
        self._name_scan_button(self.tr('Scan again'), is_next_step=True)
        self._show_buttons(self.scan_btn)
        announce(self, f'{self.panel.headline.text()}. {error_msg}')

    def _show_preview(self) -> None:
        "The found files, or that there are none. Also after files were skipped."
        self.progress_bar.hide()
        remaining = [file for course in self._preview_model.get_remaining_courses() for file in course.files]
        skipped = self._preview_model.rowCount() - len(remaining)
        if not self._preview_model.rowCount() and not self._has_skipped_files and self.config.has_no_chosen_course():
            self._show_that_no_course_is_chosen()
        elif not self._preview_model.rowCount() and not self._has_skipped_files:
            self.panel.show_state(
                'circle-check',
                'success',
                self.tr('No new files'),
                self.tr('You have all files of the courses and options that you chose.'),
            )
            self.empty_state.show_reason(
                'circle-check',
                'success',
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
            size = size_text(sum(usable_size(file.content_filesize) for file in remaining))
            details = self.tr('{} in total.').format(size)
            if skipped:
                details += ' ' + self._count(
                    skipped, self.tr('1 more file is always skipped.'), self.tr('{} more files are always skipped.')
                )
            headline = self._count(len(remaining), self.tr('1 file to download'), self.tr('{} files to download'))
            self.panel.show_state('download', 'accent', headline, details)
        self._show_list(self._preview_model.rowCount() > 0)
        self._name_scan_button(self.tr('Scan again'), is_next_step=not remaining)
        self._show_buttons(*([self.scan_btn, self.start_btn] if remaining else [self.scan_btn]))
        self._keep_room_in_the_skip_bar()
        self._update_skip_buttons_enabled()

    def _show_that_no_course_is_chosen(self) -> None:
        self.panel.show_state(
            'circle-alert',
            'warning',
            self.tr('No course is chosen'),
            self.tr('Go to Courses and tick the courses that you want to download.'),
        )
        self.empty_state.show_reason(
            'graduation-cap',
            'accent',
            self.tr('Nothing to download'),
            self.tr('Moodle-DL downloads only chosen courses.'),
        )

    def _show_list(self, has_files: bool) -> None:
        self._list_area.setCurrentIndex(1 if has_files else 0)
        if has_files:
            is_preview = self._phase == Phase.PREVIEW
            self.table_view.show_model(self._preview_model if is_preview else self._task_model)
            self.table_view.setAccessibleName(self.tr('Files'))
            self.table_view.setAccessibleDescription(
                self.tr('Space ticks a file that you want to skip.')
                if is_preview
                else self.tr('Space skips a file while it is downloaded.')
            )
        self.skip_bar.setVisible(has_files and self._phase == Phase.PREVIEW)

    @staticmethod
    def _count(number: int, one: str, many: str) -> str:
        return one if number == 1 else many.format(number)

    # -------------------------------------------------------------------
    # Scan
    # -------------------------------------------------------------------

    def invalidate(self) -> None:
        """The found files or the result may no longer fit to the settings, so the next on_show() scans again."""
        self._is_outdated = True

    def on_show(self) -> None:
        """Called when this page becomes visible."""
        if self._phase == Phase.IDLE or (self._is_outdated and self._phase in (Phase.PREVIEW, Phase.DONE)):
            self._scan(self._is_full_scan)
        else:
            # The options can have changed on another page.
            self._update_full_scan_hint()

    def _scan(self, is_full: bool) -> None:
        "`is_full` is the full sync of the core, for this one scan."
        self._is_outdated = False
        self._is_full_scan = is_full
        self._has_skipped_files = False
        self._preview_model.set_data([], [])
        self._task_model.set_tasks([])
        if self._workers.is_running:
            self._phase = Phase.WAITING_FOR_THE_LAST_RUN
            self._show_waiting_for_the_last_run()
            return

        self._phase = Phase.SCANNING
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self._show_scanning()

        # Reload config in case it changed
        try:
            self.config.load()
        except ConfigHelper.NoConfigError as error:
            self._on_fetch_error(str(error))
            return

        self._workers.start(
            FetchWorker(self.config, replace(self.opts, full_sync=is_full)),
            {'fetch_finished': self._on_fetch_finished, 'error_occurred': self._on_fetch_error},
        )

    def _on_last_run_ended(self) -> None:
        if self._phase == Phase.WAITING_FOR_THE_LAST_RUN:
            self._scan(self._is_full_scan)

    def _on_fetch_finished(self, courses, database) -> None:
        """Scan complete: populate the preview table."""
        self._fetched_database = database
        self.unsetCursor()
        if self._is_outdated:
            self._scan(self._is_full_scan)
            return
        self._phase = Phase.PREVIEW
        self._preview_model.set_data(courses, self.config.get_always_skip_files())
        self._show_preview()
        announce(self, f'{self.panel.headline.text()}. {self.panel.details.text()}')

    def _on_fetch_error(self, error_msg: str) -> None:
        self.unsetCursor()
        self._phase = Phase.IDLE
        self._show_scan_error(error_msg)

    # -------------------------------------------------------------------
    # Download
    # -------------------------------------------------------------------

    def _on_start_download(self) -> None:
        """User clicked Start Download: download the remaining files."""
        remaining_courses = self._preview_model.get_remaining_courses()
        if not remaining_courses:
            return

        self._phase = Phase.DOWNLOADING
        self._is_full_scan = False
        self._is_cancelled = False
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self._task_model.set_tasks([])
        self.panel.show_state('download', 'accent', self.tr('The download starts...'), '')
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self._show_list(True)
        self._show_buttons(self.cancel_btn)

        self._download_worker = DownloadWorker(self.config, self.opts, remaining_courses, self._fetched_database)
        self._workers.start(
            self._download_worker,
            {
                'download_started': self._on_download_started,
                'download_finished': self._on_download_finished,
                'error_occurred': self._on_download_error,
            },
        )

    def _on_download_started(self, download_service) -> None:
        self._download_service = download_service
        self._task_model.set_tasks(download_service.all_tasks)
        self._poll_status()
        announce(self, self.panel.headline.text())
        self._poll_timer.start()

    def _on_download_finished(self, failed: list) -> None:
        self._poll_timer.stop()
        self._task_model.end_run()
        self._phase = Phase.NOTIFYING
        self._show_result()
        self._download_service = None
        self._workers.start(
            NotifyWorker(self.config, self._fetched_database),
            {'notify_finished': self._on_notify_done, 'error_occurred': self._on_notify_done},
        )
        if failed:
            self._show_failed_files(failed)

    def _show_result(self) -> None:
        counts = self._task_model.count_outcomes()
        icon, color_role, headline, details = self._describe_result(counts)
        if self._phase == Phase.NOTIFYING:
            details += ' ' + self.tr('The notifications are sent...')
        self.panel.show_state(icon, color_role, headline, details)
        # After a cancel, the bar stays where it was.
        if not self._is_cancelled:
            self.progress_bar.setValue(100)
        self._show_buttons()
        if self._phase == Phase.NOTIFYING:
            announce(self, f'{headline}. {details}')

    def _describe_result(self, counts: Counter) -> tuple[str, str, str, str]:
        "The icon, its colour, the headline and the details."
        if self.opts.without_downloading_files:
            return (
                'circle-check',
                'success',
                self.tr('Saved as known, nothing was downloaded'),
                self.tr('Download complete. The flag --without-downloading-files is set.'),
            )
        if self._is_cancelled:
            details = self.tr('{} of {} files are downloaded.').format(counts[Outcome.DONE], counts.total())
            if counts[Outcome.FAILED]:
                details += ' ' + self.tr('{} failed.').format(counts[Outcome.FAILED])
            details += ' ' + self.tr('The next scan finds the others again.')
            return 'circle-alert', 'warning', self.tr('You cancelled the download'), details

        details = self.tr('Download complete. {} succeeded, {} failed.').format(
            counts[Outcome.DONE], counts[Outcome.FAILED]
        )
        if counts[Outcome.SKIPPED]:
            details += ' ' + self.tr('{} skipped.').format(counts[Outcome.SKIPPED])
        if counts[Outcome.NOT_AVAILABLE]:
            details += ' ' + self.tr('{} missing on Moodle or too large, tried again next time.').format(
                counts[Outcome.NOT_AVAILABLE]
            )
        if counts[Outcome.FAILED]:
            details += ' ' + self.tr('Scan again to get the missing files.')
        if counts[Outcome.FAILED] or counts[Outcome.NOT_AVAILABLE]:
            return 'triangle-alert', 'warning', self.tr('Finished, but some files are missing'), details
        if counts[Outcome.SKIPPED]:
            return 'circle-check', 'success', self.tr('Finished, without the files that you skipped'), details
        return 'circle-check', 'success', self.tr('All files are downloaded'), details

    def _show_failed_files(self, failed: list[str]) -> None:
        tell(
            self,
            self.tr('Some files could not be downloaded'),
            self.tr('Scan again later to try them once more.'),
            details='\n'.join(failed),
        )

    def _on_notify_done(self, *_args) -> None:
        """Called after post-download notifications complete (or fail)."""
        self._phase = Phase.DONE
        self.unsetCursor()
        self._show_result()
        self._name_scan_button(
            self.tr('Scan again'), is_next_step=self.panel.progress_bar.property('kind') != 'success'
        )
        self._show_buttons(self.scan_btn)

    def _on_download_error(self, error_msg: str) -> None:
        self._poll_timer.stop()
        self.unsetCursor()
        self._download_service = None
        self._phase = Phase.DONE
        self._task_model.end_run()
        self.panel.show_state('circle-alert', 'error', self.tr('The download stopped with an error'), error_msg)
        self.progress_bar.hide()
        self._name_scan_button(self.tr('Scan again'), is_next_step=True)
        self._show_buttons(self.scan_btn)
        announce(self, f'{self.panel.headline.text()}. {error_msg}')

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
        if self._phase == Phase.PREVIEW:
            self._remove_always_skip_entries({row})
        elif self._phase == Phase.DOWNLOADING and self._task_model.skip(row):
            logging.info('Skip requested for file %d', row)

    def _skip_entries(self, rows) -> None:
        """Remove given rows from preview (one-time skip)."""
        self._has_skipped_files = True
        self._preview_model.remove_rows(rows)
        self._show_preview()

    def _always_skip_entries(self, rows) -> None:
        """Mark rows as always-skipped (greyed-out + strikethrough), persist to config."""
        rows = {r for r in rows if not self._preview_model.is_always_skipped(r)}
        if not rows:
            return
        always_skip = set(self.config.get_always_skip_files())
        for row in rows:
            course, file = self._preview_model.get_entry(row)
            always_skip.add(always_skip_key(course.id, file))
        self.config.set_property('always_skip_files', sorted(always_skip))
        self._preview_model.mark_always_skipped(rows)
        self._show_preview()

    def _remove_always_skip_entries(self, rows) -> None:
        """Restore rows from always-skipped state, update config."""
        rows = {r for r in rows if self._preview_model.is_always_skipped(r)}
        if not rows:
            return
        always_skip = set(self.config.get_always_skip_files())
        for row in rows:
            course, file = self._preview_model.get_entry(row)
            key = always_skip_key(course.id, file)
            if key in always_skip:
                always_skip.discard(key)
            else:
                always_skip.discard(always_skip_key_without_type(course.id, file))
        self.config.set_property('always_skip_files', sorted(always_skip))
        self._preview_model.unmark_always_skipped(rows)
        self._show_preview()

    def _on_skip_selected(self) -> None:
        self._skip_entries(self._preview_model.selected_rows())

    def _on_always_skip_selected(self) -> None:
        self._always_skip_entries(self._preview_model.selected_rows())

    def _on_table_context_menu(self, pos) -> None:
        if self._phase != Phase.PREVIEW:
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

        menu.exec(self.table_view.viewport().mapToGlobal(pos))

    def _update_skip_buttons_enabled(self) -> None:
        "Says what the ticks do, and how many files the buttons are about."
        ticked = len(self._preview_model.selected_rows())
        self.skip_hint.setText(self._skip_hint_text(ticked))
        self.skip_selected_btn.setText(self._skip_text(ticked))
        self.always_skip_selected_btn.setText(self._always_skip_text(ticked))
        had_focus = self.skip_selected_btn.hasFocus() or self.always_skip_selected_btn.hasFocus()
        for skip_button in (self.skip_selected_btn, self.always_skip_selected_btn):
            skip_button.setEnabled(ticked > 0)
        if had_focus and not ticked:
            (self.table_view if self.table_view.isVisible() else self.scan_btn).setFocus()

    def _skip_hint_text(self, ticked: int) -> str:
        if ticked:
            return self._count(
                ticked,
                self.tr('1 file is ticked. Choose: skip it only this time, or always. Otherwise it is downloaded.'),
                self.tr(
                    '{} files are ticked. Choose: skip them only this time, or always. Otherwise they are downloaded.'
                ),
            )
        skipped = len(self._preview_model.always_skipped_rows())
        if skipped and skipped == self._preview_model.rowCount():
            return self.tr('All files in this list are always skipped. The arrow in front of a file stops that.')
        if skipped:
            return self.tr('All files are downloaded, except the crossed out ones. Tick the ones you want to skip.')
        return self.tr('All files in this list are downloaded. Tick the ones you want to skip.')

    def _skip_text(self, ticked: int) -> str:
        if not ticked:
            return self.tr('Skip this time')
        return self._count(ticked, self.tr('Skip 1 file this time'), self.tr('Skip {} files this time'))

    def _always_skip_text(self, ticked: int) -> str:
        if not ticked:
            return self.tr('Always skip')
        return self._count(ticked, self.tr('Always skip 1 file'), self.tr('Always skip {} files'))

    def _keep_room_in_the_skip_bar(self) -> None:
        "The list must not move below the mouse when a file is ticked."
        numbers = (0, 1, self._preview_model.rowCount())
        self.skip_hint.keep_room_for([self._skip_hint_text(number) for number in numbers])
        for skip_button, text_for in (
            (self.skip_selected_btn, self._skip_text),
            (self.always_skip_selected_btn, self._always_skip_text),
        ):
            widths = []
            for number in numbers:
                skip_button.setText(text_for(number))
                widths.append(skip_button.sizeHint().width())
            skip_button.setMinimumWidth(max(widths))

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
            keep=self.tr('Keep downloading'),
            is_dangerous=True,
        ):
            return
        # The download can have ended while the question was open.
        if self._phase == Phase.DOWNLOADING:
            self._is_cancelled = True
            self._show_buttons()
            self.cancel_all()
            self._poll_status()

    def cancel_all(self) -> None:
        """Ask a running download to stop, without waiting for it."""
        if self._download_worker is not None:
            self._download_worker.request_cancel()

    def log_out(self) -> None:
        "The next login can belong to somebody else, so nothing of this one stays on the page."
        self.cancel_all()
        self._workers.drop()
        self._poll_timer.stop()
        self._download_service = None
        self._task_model.set_tasks([])
        self._reset_to_idle()

    def _reset_to_idle(self) -> None:
        self._phase = Phase.IDLE
        self._is_outdated = False
        self._is_full_scan = False
        self.unsetCursor()
        self._fetched_database = None
        self._preview_model.set_data([], [])
        self._show_idle()
