import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import QMenu, QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.dialogs.confirm import confirm
from moodle_dl.gui.i18n import size_text
from moodle_dl.gui.icon_loader import set_icon
from moodle_dl.gui.pages.download_models import Phase, PreviewTableModel, TaskTableModel
from moodle_dl.gui.theme import SPACE, SPACE_LARGE, set_kind
from moodle_dl.gui.widgets.empty_state import EmptyState
from moodle_dl.gui.widgets.file_table import FileTable
from moodle_dl.gui.widgets.forms import button, text_label
from moodle_dl.gui.widgets.run_panel import RunPanel, TextWithButtons
from moodle_dl.gui.workers import DownloadWorker, FetchWorker, NotifyWorker
from moodle_dl.moodle.always_skip import always_skip_key, always_skip_key_without_type
from moodle_dl.types import DownloadStatus, TaskState

SHOWN_FAILED_FILES = 20


class DownloadPage(QWidget):
    def __init__(self, config: ConfigHelper, opts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self._phase = Phase.IDLE
        self._fetch_worker = None
        self._download_worker = None
        self._notify_worker = None
        self._download_service = None
        self._is_cancelled = False
        self._has_skipped_files = False
        self._fetched_courses = None
        self._fetched_database = None
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(500)
        self._poll_timer.timeout.connect(self._poll_status)

        self._setup_ui()
        self._setup_shortcuts()
        self._show_idle()

    def _setup_ui(self) -> None:
        # Keeps the keyboard focus while no button can take it.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE)
        layout.addWidget(text_label(self.tr('Download'), 'title'))

        self.panel = RunPanel()
        self.panel.setObjectName('run_panel')
        self.stats_label = self.panel.details
        self.progress_bar = self.panel.progress_bar
        self.cancel_btn = button(self.tr('Cancel all'), 'x')
        self.cancel_btn.clicked.connect(self._on_cancel_all)
        self.scan_btn = button(self.tr('Scan Moodle'), 'search')
        self.scan_btn.clicked.connect(self._on_scan)
        self.start_btn = button(self.tr('Start download'), 'download', 'primary')
        self.start_btn.clicked.connect(self._on_start_download)
        for name, run_button in (('cancel', self.cancel_btn), ('scan', self.scan_btn), ('start', self.start_btn)):
            run_button.setObjectName(f'{name}_button')
            self.panel.add_button(run_button)
        layout.addWidget(self.panel)

        self.skip_bar = TextWithButtons(icon_size=20)
        set_kind(self.skip_bar, 'selection')
        self.skip_bar.set_icon('list-checks', 'ink')
        self.skip_hint = text_label('')
        self.skip_bar.texts.addWidget(self.skip_hint)
        self.skip_selected_btn = button('', 'skip-forward')
        self.skip_selected_btn.clicked.connect(self._on_skip_selected)
        self.skip_bar.add_button(self.skip_selected_btn)
        self.always_skip_selected_btn = button('', 'ban')
        self.always_skip_selected_btn.clicked.connect(self._on_always_skip_selected)
        self.skip_bar.add_button(self.always_skip_selected_btn)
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

    def _setup_shortcuts(self) -> None:
        for key, target in (('F5', self.scan_btn), ('Ctrl+D', self.start_btn)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(lambda target=target: target.isVisible() and target.click())
            target.setToolTip(shortcut.key().toString(QKeySequence.SequenceFormat.NativeText))

    # -------------------------------------------------------------------
    # What the page shows in each state
    # -------------------------------------------------------------------

    def _show_buttons(self, *buttons: QPushButton) -> None:
        "Only the actions that make sense now. The last one is the next step of the user, and takes over the focus."
        run_buttons = (self.cancel_btn, self.scan_btn, self.start_btn)
        had_focus = self.hasFocus() or any(run_button.hasFocus() for run_button in run_buttons)
        for run_button in run_buttons:
            run_button.setVisible(run_button in buttons)
            run_button.setEnabled(run_button in buttons)
        if had_focus:
            (buttons[-1] if buttons else self).setFocus()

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
            self.tr('Looking for new files...'),
            self.tr('This can take a minute if you have many courses.'),
        )
        self.empty_state.show_reason(
            'loader-circle',
            'accent',
            self.tr('Asking Moodle about your courses'),
            self.tr('You can keep using your computer. The list appears when the scan has finished.'),
        )
        self._show_list(False)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        self._show_buttons()
        announce(self, self.panel.headline.text())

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
        if not self._preview_model.rowCount() and not self._has_skipped_files:
            self.panel.show_state(
                'circle-check',
                'success',
                self.tr('Everything is up to date'),
                self.tr('No new or changed files found.'),
            )
            self.empty_state.show_reason(
                'circle-check',
                'success',
                self.tr('Nothing to do'),
                self.tr('You already have every file of your courses.'),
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
            size = size_text(sum(max(0, file.content_filesize) for file in remaining))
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
        self._update_skip_buttons_enabled()

    def _show_list(self, has_files: bool) -> None:
        self._list_area.setCurrentIndex(1 if has_files else 0)
        if has_files:
            is_preview = self._phase == Phase.PREVIEW
            model = self._preview_model if is_preview else self._task_model
            self.table_view.show_model(
                model, model.COL_FILENAME, model.COL_COURSE, model.COL_SELECT if is_preview else None
            )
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
        """The found files may no longer fit to the settings, so the next on_show() scans again."""
        if self._phase in (Phase.PREVIEW, Phase.DONE):
            self._reset_to_idle()

    def on_show(self) -> None:
        """Called when this page becomes visible."""
        if self._phase == Phase.IDLE:
            self._on_scan()

    def _on_scan(self) -> None:
        """Start scanning Moodle for changes."""
        self._phase = Phase.SCANNING
        self._has_skipped_files = False
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self._preview_model.set_data([], [])
        self._show_scanning()

        # Reload config in case it changed
        try:
            self.config.load()
        except ConfigHelper.NoConfigError as error:
            self._on_fetch_error(str(error))
            return

        self._fetch_worker = FetchWorker(self.config, self.opts)
        self._fetch_worker.fetch_finished.connect(self._on_fetch_finished)
        self._fetch_worker.error_occurred.connect(self._on_fetch_error)
        self._fetch_worker.start()

    def _on_fetch_finished(self, courses, database) -> None:
        """Scan complete: populate the preview table."""
        self._fetched_courses = courses
        self._fetched_database = database
        self.unsetCursor()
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
        self._download_worker.download_started.connect(self._on_download_started)
        self._download_worker.download_finished.connect(self._on_download_finished)
        self._download_worker.error_occurred.connect(self._on_download_error)
        self._download_worker.start()

    def _on_download_started(self, download_service) -> None:
        self._download_service = download_service
        self._task_model.set_tasks(download_service.all_tasks)
        self._poll_status()
        announce(self, self.panel.headline.text())
        self._poll_timer.start()

    def _on_download_finished(self, failed: list) -> None:
        self._poll_timer.stop()
        self._phase = Phase.DONE
        self.unsetCursor()
        self._task_model.refresh()
        self._show_result(self._download_service.status)
        self._download_service = None

        # The next scan reads the database, so it has to wait for the notifications.
        self._notify_worker = NotifyWorker(self.config, self._fetched_database)
        self._notify_worker.notify_finished.connect(self._on_notify_done)
        self._notify_worker.error_occurred.connect(self._on_notify_done)
        self._notify_worker.start()

        if failed and not self._is_cancelled:
            self._show_failed_files(failed)

    def _show_result(self, status: DownloadStatus) -> None:
        details = self.tr('Download complete. {} succeeded, {} failed.').format(
            status.files_downloaded, status.files_failed
        )
        if status.files_not_available > 0:
            details += ' ' + self.tr('{} missing on Moodle or too large, tried again next time.').format(
                status.files_not_available
            )
        if self._is_cancelled:
            look = ('circle-alert', 'warning', self.tr('You cancelled the download'))
        elif status.files_failed or status.files_not_available:
            look = ('triangle-alert', 'warning', self.tr('Finished, but some files are missing'))
        else:
            look = ('circle-check', 'success', self.tr('All files are downloaded'))
        if self._is_cancelled or status.files_failed:
            details += ' ' + self.tr('Scan again to get the missing files.')
        self.panel.show_state(*look, details)
        self.progress_bar.setValue(100)
        self._show_buttons()
        announce(self, f'{look[2]}. {details}')

    def _show_failed_files(self, failed: list[str]) -> None:
        lines = failed[:SHOWN_FAILED_FILES]
        if len(failed) > SHOWN_FAILED_FILES:
            lines.append(self.tr('... and {} more').format(len(failed) - SHOWN_FAILED_FILES))
        QMessageBox.warning(
            self,
            self.tr('Some files could not be downloaded'),
            self.tr('Scan again later to try them once more.') + '\n\n' + '\n'.join(lines),
        )

    def _on_notify_done(self, *_args) -> None:
        """Called after post-download notifications complete (or fail)."""
        if self._phase == Phase.DONE:
            self._name_scan_button(
                self.tr('Scan again'), is_next_step=self.panel.progress_bar.property('kind') != 'success'
            )
            self._show_buttons(self.scan_btn)

    def _on_download_error(self, error_msg: str) -> None:
        self._poll_timer.stop()
        self.unsetCursor()
        self._download_service = None
        self._phase = Phase.DONE
        self._task_model.refresh()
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
                size_text(status.bytes_downloaded),
                size_text(status.bytes_to_download),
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
        elif self._phase == Phase.DOWNLOADING:
            task = self._task_model.get_task(row)
            if task and task.status.state == TaskState.STARTED and not task.status.skip_requested:
                task.status.skip_requested = True
                logging.info('Skip requested for task %d: %s', task.task_id, task.file.content_filename)
                self._task_model.refresh()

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
            entry = self._preview_model.get_entry(row)
            if entry:
                always_skip.add(always_skip_key(entry[0].id, entry[1]))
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
            entry = self._preview_model.get_entry(row)
            if entry:
                key = always_skip_key(entry[0].id, entry[1])
                if key in always_skip:
                    always_skip.discard(key)
                else:
                    always_skip.discard(always_skip_key_without_type(entry[0].id, entry[1]))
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
        ticked = len(self._preview_model.selected_rows()) if self._phase == Phase.PREVIEW else 0
        if ticked:
            self.skip_hint.setText(
                self._count(
                    ticked,
                    self.tr('1 file is ticked. It is downloaded too, unless you skip it here.'),
                    self.tr('{} files are ticked. They are downloaded too, unless you skip them here.'),
                )
            )
        else:
            self.skip_hint.setText(self.tr('All files in this list are downloaded. Tick the ones you want to skip.'))
        self.skip_selected_btn.setText(
            self._count(ticked, self.tr('Skip 1 file this time'), self.tr('Skip {} files this time'))
        )
        self.always_skip_selected_btn.setText(
            self._count(ticked, self.tr('Always skip 1 file'), self.tr('Always skip {} files'))
        )
        had_focus = self.skip_selected_btn.hasFocus() or self.always_skip_selected_btn.hasFocus()
        for skip_button in (self.skip_selected_btn, self.always_skip_selected_btn):
            skip_button.setEnabled(ticked > 0)
            skip_button.setVisible(ticked > 0)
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
        for worker in (self._fetch_worker, self._download_worker, self._notify_worker):
            if worker is not None:
                worker.blockSignals(True)
        self._poll_timer.stop()
        self._download_service = None
        self._task_model.set_tasks([])
        self._reset_to_idle()

    def _reset_to_idle(self) -> None:
        self._phase = Phase.IDLE
        self.unsetCursor()
        self._fetched_courses = None
        self._fetched_database = None
        self._preview_model.set_data([], [])
        self._show_idle()
