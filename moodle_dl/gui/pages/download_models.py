from collections import Counter
from enum import Enum, auto

from PySide6.QtCore import QModelIndex, Qt

from moodle_dl.core.skipping import find_always_skipped_files
from moodle_dl.failures import DownloadFailure, DownloadFailureKind, classify_failed_download
from moodle_dl.gui.pages.failed_files_texts import advise_after_failures
from moodle_dl.gui.widgets.file_table import FileRow, FileTableModel
from moodle_dl.types import Course, File, TaskState

_LARGEST_SIZE = 2**63 - 1


def usable_size(size) -> int:
    "Moodle can send anything as the size of a file. 0 stands for an unknown size."
    is_whole_number = isinstance(size, int) and not isinstance(size, bool)
    return size if is_whole_number and 0 < size <= _LARGEST_SIZE else 0


class PreviewTableModel(FileTableModel):
    """The files that a scan found."""

    hidden_columns = frozenset({FileTableModel.COL_ACTION})

    def __init__(self) -> None:
        super().__init__()
        self._entries: list[tuple[Course, File]] = []
        self._ticked_rows: set[int] = set()
        self._always_skipped_rows: set[int] = set()

    def possible_states(self) -> list[str]:
        return [self.tr('Always skipped'), self.tr('Changed'), self.tr('Moved'), self.tr('New')]

    def file_row(self, row: int) -> FileRow:
        course, file = self._entries[row]
        is_skipped = row in self._always_skipped_rows
        if is_skipped:
            state = self.tr('Always skipped'), 'ban', 'muted'
        elif file.modified:
            state = self.tr('Changed'), 'pencil', 'warning'
        elif file.moved:
            state = self.tr('Moved'), 'folder-input', 'info'
        else:
            state = self.tr('New'), 'circle-plus', 'info'
        return FileRow(
            file.content_filename,
            course.fullname,
            usable_size(file.content_filesize),
            *state,
            is_ticked=None if is_skipped else row in self._ticked_rows,
            action=self.tr('Stop skipping {}').format(file.content_filename) if is_skipped else '',
            is_crossed_out=is_skipped,
        )

    def set_data(self, courses, always_skip_files) -> None:
        """Populate the model from courses. Filters out deleted files."""
        self.beginResetModel()
        self._entries = []
        self._ticked_rows.clear()
        self._always_skipped_rows.clear()
        for course in courses:
            skipped_ids = {id(file) for file in find_always_skipped_files(course, always_skip_files)}
            for file in course.files:
                if not file.deleted:
                    if id(file) in skipped_ids:
                        self._always_skipped_rows.add(len(self._entries))
                    self._entries.append((course, file))
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self._entries)

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        row = index.row()
        if (
            role != Qt.ItemDataRole.CheckStateRole
            or index.column() != self.COL_SELECT
            or row in self._always_skipped_rows
        ):
            return False
        if value == Qt.CheckState.Checked:
            self._ticked_rows.add(row)
        else:
            self._ticked_rows.discard(row)
        self.dataChanged.emit(index, index, [role])
        return True

    def remove_rows(self, rows) -> None:
        self._ticked_rows.clear()
        # Not with a reset, so that the view keeps the place in the list.
        for row in sorted(rows, reverse=True):
            self.beginRemoveRows(QModelIndex(), row, row)
            del self._entries[row]
            self._always_skipped_rows = {
                other - 1 if other > row else other for other in self._always_skipped_rows if other != row
            }
            self.endRemoveRows()

    def tick_all(self) -> None:
        self._ticked_rows = set(range(len(self._entries))) - self._always_skipped_rows
        self._report_change()

    def mark_always_skipped(self, rows) -> None:
        """Mark rows as always-skipped (visual only; the caller persists the config)."""
        self._always_skipped_rows |= set(rows)
        self._ticked_rows -= set(rows)
        self._report_change()

    def unmark_always_skipped(self, rows) -> None:
        """Restore rows from always-skipped state."""
        self._always_skipped_rows -= set(rows)
        self._report_change()

    def _report_change(self) -> None:
        if self._entries:
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1))

    def is_always_skipped(self, row) -> bool:
        return row in self._always_skipped_rows

    def always_skipped_rows(self) -> set[int]:
        return set(self._always_skipped_rows)

    def selected_rows(self) -> set[int]:
        return set(self._ticked_rows)

    def get_remaining_courses(self) -> list[Course]:
        """The courses with the files that are downloaded, without the always-skipped ones."""
        course_map = {}
        for row, (course, file) in enumerate(self._entries):
            if row in self._always_skipped_rows:
                continue
            if course.id not in course_map:
                remaining = Course(course.id, course.fullname, naming=course.naming)
                remaining.overwrite_name_with = course.overwrite_name_with
                remaining.create_directory_structure = course.create_directory_structure
                remaining.excluded_sections = course.excluded_sections
                course_map[course.id] = remaining
            course_map[course.id].files.append(file)
        return list(course_map.values())

    def entries(self) -> list[tuple[Course, File]]:
        return list(self._entries)

    def get_entry(self, row: int) -> tuple[Course, File]:
        return self._entries[row]


class Outcome(Enum):
    "Where a file of a run stands, or how it ended."

    WAITING = auto()
    RUNNING = auto()
    DONE = auto()
    # The user skipped this one file.
    SKIPPED = auto()
    # The user cancelled the whole run.
    CANCELLED = auto()
    FAILED = auto()
    NOT_AVAILABLE = auto()
    # The run ended with an error before the file was done.
    UNFINISHED = auto()


_OUTCOME_LOOKS = {
    Outcome.WAITING: ('clock', 'muted'),
    Outcome.RUNNING: ('download', 'info'),
    Outcome.DONE: ('circle-check', 'success'),
    Outcome.SKIPPED: ('skip-forward', 'muted'),
    Outcome.CANCELLED: ('x', 'muted'),
    Outcome.FAILED: ('circle-x', 'error'),
    Outcome.NOT_AVAILABLE: ('circle-alert', 'warning'),
    Outcome.UNFINISHED: ('circle-alert', 'warning'),
}


_PROBLEMS = {Outcome.FAILED, Outcome.NOT_AVAILABLE, Outcome.UNFINISHED}


class TaskTableModel(FileTableModel):
    """The files of a run."""

    has_progress = True

    def __init__(self) -> None:
        super().__init__()
        self._words = {
            Outcome.WAITING: self.tr('Waiting'),
            Outcome.RUNNING: self.tr('Downloading'),
            Outcome.DONE: self.tr('Done'),
            Outcome.SKIPPED: self.tr('Skipped'),
            Outcome.CANCELLED: self.tr('Cancelled'),
            Outcome.FAILED: self.tr('Failed'),
            Outcome.NOT_AVAILABLE: self.tr('Not available'),
            Outcome.UNFINISHED: self.tr('Not finished'),
        }
        self._tasks = []
        self._skipped_task_ids: set[int] = set()
        self._is_run_over = False
        self._reported_rows: list[FileRow] = []

    @property
    def hidden_columns(self) -> frozenset[int]:
        "After a run nothing can be skipped any more, so the names get the room of the buttons."
        return frozenset({self.COL_SELECT, self.COL_ACTION} if self._is_run_over else {self.COL_SELECT})

    def possible_states(self) -> list[str]:
        return list(self._words.values())

    def set_tasks(self, tasks) -> None:
        "The files of a new run."
        self.beginResetModel()
        self._tasks = list(tasks)
        self._skipped_task_ids.clear()
        self._is_run_over = False
        self._reported_rows = [self.file_row(row) for row in range(len(tasks))]
        self.endResetModel()

    def end_run(self) -> None:
        "No file changes any more, so none is waiting or running."
        self._is_run_over = True
        self._put_problems_first()
        self.refresh()

    def _put_problems_first(self) -> None:
        "Nobody should search for the one failed file in a long list."
        order = sorted(range(len(self._tasks)), key=lambda row: self.outcome(self._tasks[row]) not in _PROBLEMS)
        new_rows = {old_row: new_row for new_row, old_row in enumerate(order)}
        self.layoutAboutToBeChanged.emit()
        old_indexes = self.persistentIndexList()
        self._tasks = [self._tasks[row] for row in order]
        self._reported_rows = [self._reported_rows[row] for row in order]
        self.changePersistentIndexList(
            old_indexes, [self.index(new_rows[index.row()], index.column()) for index in old_indexes]
        )
        self.layoutChanged.emit()

    def refresh(self) -> None:
        "Reports only the files that changed, because a screen reader can read every reported cell."
        for row, reported in enumerate(self._reported_rows):
            file_row = self.file_row(row)
            if file_row != reported:
                self._reported_rows[row] = file_row
                self.dataChanged.emit(self.index(row, 0), self.index(row, self.COLUMN_COUNT - 1))

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self._tasks)

    def file_row(self, row: int) -> FileRow:
        task = self._tasks[row]
        outcome = self.outcome(task)
        size = usable_size(usable_size(task.file.content_filesize) + usable_size(task.status.external_total_size))
        is_running = outcome == Outcome.RUNNING
        percent = min(100, int(task.status.bytes_downloaded * 100 / size)) if is_running and size else None
        return FileRow(
            task.file.content_filename,
            task.course.fullname,
            size,
            self._words[outcome],
            *_OUTCOME_LOOKS[outcome],
            state_details=task.status.get_error_text() if outcome == Outcome.FAILED else '',
            percent=percent,
            action=self.tr('Skip {}').format(task.file.content_filename) if is_running else '',
        )

    def outcome(self, task) -> Outcome:
        state = task.status.state
        if state == TaskState.FINISHED:
            return Outcome.DONE
        if state == TaskState.NOT_AVAILABLE:
            return Outcome.NOT_AVAILABLE
        if task.status.skip_requested:
            return Outcome.SKIPPED if task.task_id in self._skipped_task_ids else Outcome.CANCELLED
        if state == TaskState.FAILED:
            return Outcome.FAILED
        if self._is_run_over:
            return Outcome.UNFINISHED
        return Outcome.RUNNING if state == TaskState.STARTED else Outcome.WAITING

    def count_outcomes(self) -> Counter:
        return Counter(self.outcome(task) for task in self._tasks)

    def has_videos_of_other_websites(self) -> bool:
        "Whether yt-dlp has saved something"
        return any(task.status.yt_dlp_current_file and self.outcome(task) == Outcome.DONE for task in self._tasks)

    def count_failed_videos(self) -> int:
        "Those that yt-dlp could not download"
        return self.kinds_of_failures().count(DownloadFailureKind.VIDEO)

    def kinds_of_failures(self) -> list[DownloadFailureKind]:
        "One for each failed file"
        return [failure.kind for failure in self._failures()]

    def servers_to_allow(self) -> list[str]:
        "One for each failed file that the user can get by allowing its server without encryption"
        return [failure.server_to_allow for failure in self._failures() if failure.server_to_allow]

    def _failures(self) -> list[DownloadFailure]:
        return [
            classify_failed_download(task.status.error) for task in self._tasks if self.outcome(task) == Outcome.FAILED
        ]

    def describe_result(
        self, is_cancelled: bool, is_without_download: bool, can_scan_help: bool = True
    ) -> tuple[str, str, str, str]:
        """
        @param can_scan_help: Whether another scan can bring the failed files
        @return: The icon, its colour, the headline and the details of a run that is over.
        """
        counts = self.count_outcomes()
        if is_without_download:
            return (
                'circle-check',
                'success',
                self.tr('Saved as known, nothing was downloaded'),
                self.tr('The flag --without-downloading-files is set.'),
            )
        if is_cancelled:
            details = [self.tr('{} of {} files are downloaded.').format(counts[Outcome.DONE], counts.total())]
            if counts[Outcome.FAILED]:
                details.append(self.tr('{} failed.').format(counts[Outcome.FAILED]))
            if counts[Outcome.DONE] < counts.total():
                details.append(self.tr('The next scan finds the others again.'))
            return 'circle-alert', 'warning', self.tr('You cancelled the download'), ' '.join(details)

        texts = {
            Outcome.DONE: self.tr('{} downloaded.'),
            Outcome.FAILED: self.tr('{} failed.'),
            Outcome.SKIPPED: self.tr('{} skipped.'),
            Outcome.NOT_AVAILABLE: self.tr('{} not available on Moodle or too large.'),
        }
        details = [text.format(counts[outcome]) for outcome, text in texts.items() if counts[outcome]]
        if counts[Outcome.FAILED] and can_scan_help:
            details.append(advise_after_failures(self.kinds_of_failures()))
        if counts[Outcome.FAILED] or counts[Outcome.NOT_AVAILABLE]:
            icon, color_role = 'triangle-alert', 'warning'
            missing = counts[Outcome.FAILED] + counts[Outcome.NOT_AVAILABLE]
            headline = self.tr('Finished, {} of {} files not downloaded').format(missing, counts.total())
        elif counts[Outcome.SKIPPED]:
            icon, color_role = 'circle-check', 'success'
            headline = self.tr('Finished, without the files that you skipped')
        else:
            icon, color_role = 'circle-check', 'success'
            headline = self.tr('All files are downloaded')
        return icon, color_role, headline, ' '.join(details)

    def skip(self, row: int) -> bool:
        "@return: False if the file is not downloaded at the moment."
        task = self._tasks[row]
        if self.outcome(task) != Outcome.RUNNING:
            return False
        self._skipped_task_ids.add(task.task_id)
        task.request_skip()
        self.refresh()
        return True
