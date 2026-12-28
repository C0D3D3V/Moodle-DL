from enum import Enum, auto

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from moodle_dl.gui.i18n import size_text
from moodle_dl.moodle.always_skip import find_always_skipped_files
from moodle_dl.types import Course, TaskState


class Phase(Enum):
    IDLE = auto()
    SCANNING = auto()
    PREVIEW = auto()
    DOWNLOADING = auto()
    DONE = auto()


# What a cell of the status column shows besides its text: the icon, the colour and how far a download is.
STATE_ICON_ROLE = Qt.ItemDataRole.UserRole + 1
STATE_COLOR_ROLE = Qt.ItemDataRole.UserRole + 2
PERCENT_ROLE = Qt.ItemDataRole.UserRole + 3
# The course and the size, shown below the name when there is no room for their columns.
DETAILS_ROLE = Qt.ItemDataRole.UserRole + 4
IS_CROSSED_OUT_ROLE = Qt.ItemDataRole.UserRole + 5
# True if the row has an action of its own: skip a running download, or stop skipping a file.
HAS_ACTION_ROLE = Qt.ItemDataRole.UserRole + 6


# ---------------------------------------------------------------------------
# Preview table model
# ---------------------------------------------------------------------------


class PreviewTableModel(QAbstractTableModel):
    """Table model for displaying files pending download in preview."""

    COL_SELECT = 0
    # The column with the action of a row, see HAS_ACTION_ROLE
    COL_ACTION = COL_SELECT
    COL_FILENAME = 1
    COL_COURSE = 2
    COL_SIZE = 3
    COL_STATUS = 4
    COLUMN_COUNT = 5

    def __init__(self) -> None:
        super().__init__()
        # User-facing header labels are translated here so they re-translate via self.tr.
        self._headers = [self.tr('Skip?'), self.tr('File'), self.tr('Course'), self.tr('Size'), self.tr('State')]
        self._entries = []  # list of (course, file, row_index)
        self._selected = set()  # row indices currently checked
        self._always_skipped_rows = set()  # row indices of always-skipped entries

    def widest_texts(self) -> dict[int, list[str]]:
        "The texts that decide how wide a column has to be. Columns with a free width are left out."
        return {
            self.COL_SELECT: [self._headers[self.COL_SELECT]],
            self.COL_SIZE: [size_text(1023 * 1024**2), self.tr('unknown size')],
            self.COL_STATUS: [self.tr('Always skipped'), self.tr('Changed'), self.tr('Moved'), self.tr('New')],
        }

    def set_data(self, courses, always_skip_files) -> None:
        """Populate the model from courses. Filters out deleted files."""
        self.beginResetModel()
        self._entries = []
        self._selected.clear()
        self._always_skipped_rows.clear()
        idx = 0
        for course in courses:
            skipped_ids = {id(file) for file in find_always_skipped_files(course, always_skip_files)}
            for f in course.files:
                if not f.deleted:
                    row = len(self._entries)
                    self._entries.append((course, f, idx))
                    if id(f) in skipped_ids:
                        self._always_skipped_rows.add(row)
                    idx += 1
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self._entries)

    def columnCount(self, parent=QModelIndex()) -> int:
        return self.COLUMN_COUNT

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self._headers[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self._entries):
            return None

        row = index.row()
        course, file, _ = self._entries[row]
        col = index.column()
        is_skipped = row in self._always_skipped_rows

        if role == Qt.ItemDataRole.CheckStateRole and col == self.COL_SELECT and not is_skipped:
            return Qt.CheckState.Checked if row in self._selected else Qt.CheckState.Unchecked
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self._text(col, course, file, is_skipped)
        if role == Qt.ItemDataRole.AccessibleTextRole and col == self.COL_SELECT:
            if is_skipped:
                return self.tr('Always skipped. Press Space to download it again.')
            return self.tr('Skip {}').format(file.content_filename)
        if role == DETAILS_ROLE:
            return f'{course.fullname}, {self._text(self.COL_SIZE, course, file, is_skipped)}'
        if role == IS_CROSSED_OUT_ROLE:
            return is_skipped
        if role == HAS_ACTION_ROLE:
            return is_skipped and col == self.COL_SELECT
        if role in (STATE_ICON_ROLE, STATE_COLOR_ROLE) and col == self.COL_STATUS:
            return self._state_look(file, is_skipped)[0 if role == STATE_ICON_ROLE else 1]
        if role == Qt.ItemDataRole.TextAlignmentRole and col == self.COL_SIZE:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        return None

    def _text(self, col, course, file, is_skipped) -> str | None:
        if col == self.COL_FILENAME:
            return file.content_filename
        if col == self.COL_COURSE:
            return course.fullname
        if col == self.COL_SIZE:
            return size_text(file.content_filesize) if file.content_filesize > 0 else self.tr('unknown size')
        if col == self.COL_STATUS:
            if is_skipped:
                return self.tr('Always skipped')
            if file.modified:
                return self.tr('Changed')
            if file.moved:
                return self.tr('Moved')
            return self.tr('New')
        return None

    @staticmethod
    def _state_look(file, is_skipped) -> tuple[str, str]:
        if is_skipped:
            return 'ban', 'muted'
        if file.modified:
            return 'pencil', 'warning'
        if file.moved:
            return 'folder-input', 'info'
        return 'circle-plus', 'info'

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role == Qt.ItemDataRole.CheckStateRole and index.column() == self.COL_SELECT:
            row = index.row()
            if row in self._always_skipped_rows:
                return False
            if value == Qt.CheckState.Checked:
                self._selected.add(row)
            else:
                self._selected.discard(row)
            self.dataChanged.emit(index, index, [role])
            return True
        return False

    def flags(self, index):
        flags = super().flags(index)
        if index.column() == self.COL_SELECT and index.row() not in self._always_skipped_rows:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def remove_row(self, row) -> None:
        """Remove a single entry (one-time skip)."""
        if 0 <= row < len(self._entries):
            self.beginRemoveRows(QModelIndex(), row, row)
            self._entries.pop(row)
            self._selected.discard(row)
            self._selected = {r - 1 if r > row else r for r in self._selected}
            self._always_skipped_rows.discard(row)
            self._always_skipped_rows = {r - 1 if r > row else r for r in self._always_skipped_rows}
            self.endRemoveRows()

    def remove_rows(self, rows) -> None:
        """Batch-remove multiple rows."""
        if not rows:
            return
        kept_rows = [row for row in range(len(self._entries)) if row not in set(rows)]
        self.beginResetModel()
        self._entries = [self._entries[row] for row in kept_rows]
        self._selected.clear()
        self._always_skipped_rows = {
            new_row for new_row, old_row in enumerate(kept_rows) if old_row in self._always_skipped_rows
        }
        self.endResetModel()

    def mark_always_skipped(self, rows) -> None:
        """Mark rows as always-skipped (visual only; the caller persists the config)."""
        self._always_skipped_rows |= set(rows)
        self._selected -= set(rows)
        if self._entries:
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1))

    def unmark_always_skipped(self, rows) -> None:
        """Restore rows from always-skipped state."""
        self._always_skipped_rows -= set(rows)
        if self._entries:
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1))

    def is_always_skipped(self, row) -> bool:
        return row in self._always_skipped_rows

    def selected_rows(self) -> set:
        return set(self._selected)

    def has_selection(self) -> bool:
        return len(self._selected) > 0

    def get_remaining_courses(self):
        """Build a filtered list of Course objects from remaining entries (excludes always-skipped)."""
        course_map = {}
        for i, (course, file, _) in enumerate(self._entries):
            if i in self._always_skipped_rows:
                continue
            if course.id not in course_map:
                c = Course(course.id, course.fullname)
                c.overwrite_name_with = course.overwrite_name_with
                c.create_directory_structure = course.create_directory_structure
                c.excluded_sections = course.excluded_sections
                course_map[course.id] = c
            course_map[course.id].files.append(file)
        return list(course_map.values())

    def get_entry(self, row):
        """Return (course, file, idx) tuple for the given row."""
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None


# ---------------------------------------------------------------------------
# Download task table model
# ---------------------------------------------------------------------------


class TaskTableModel(QAbstractTableModel):
    """Table model for displaying download tasks."""

    COL_FILENAME = 0
    COL_COURSE = 1
    COL_SIZE = 2
    COL_STATUS = 3
    COL_SKIP = 4
    COL_ACTION = COL_SKIP
    COLUMN_COUNT = 5

    def __init__(self) -> None:
        super().__init__()
        # User-facing header labels are translated here so they re-translate via self.tr.
        self._headers = [self.tr('File'), self.tr('Course'), self.tr('Size'), self.tr('State'), '']
        self._tasks = []

    def widest_texts(self) -> dict[int, list[str]]:
        return {
            self.COL_SIZE: [size_text(1023 * 1024**2), self.tr('unknown size')],
            self.COL_STATUS: [
                self.tr('Done'),
                self.tr('Skipped'),
                self.tr('Failed'),
                self.tr('Not available'),
                self.tr('Downloading'),
                self.tr('Waiting'),
            ],
            self.COL_SKIP: [self.tr('Skip')],
        }

    def set_tasks(self, tasks) -> None:
        """Replace the task list and reset the model."""
        self.beginResetModel()
        self._tasks = tasks
        self.endResetModel()

    def refresh(self) -> None:
        """Notify the view that all data may have changed."""
        if self._tasks:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._tasks) - 1, self.COLUMN_COUNT - 1),
            )

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self._tasks)

    def columnCount(self, parent=QModelIndex()) -> int:
        return self.COLUMN_COUNT

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self._headers[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self._tasks):
            return None

        task = self._tasks[index.row()]
        col = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(col, task)
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == self.COL_STATUS and task.status.state == TaskState.FAILED:
                return task.status.get_error_text()
            return self._text(col, task)
        if role == Qt.ItemDataRole.AccessibleTextRole:
            percent = self._percent(task)
            if col == self.COL_STATUS and self._is_running(task) and percent is not None:
                return f'{self._text(col, task)}, {percent} %'
            if col == self.COL_SKIP and self._is_running(task):
                return self.tr('Skip {}').format(task.file.content_filename)
        if role == DETAILS_ROLE:
            return f'{task.course.fullname}, {self._text(self.COL_SIZE, task)}'
        if role in (STATE_ICON_ROLE, STATE_COLOR_ROLE) and col == self.COL_STATUS:
            return self._state(task)[1 if role == STATE_ICON_ROLE else 2]
        if role == PERCENT_ROLE and col == self.COL_STATUS and self._is_running(task):
            return self._percent(task)
        if role == HAS_ACTION_ROLE:
            return col == self.COL_SKIP and self._is_running(task)
        if role == Qt.ItemDataRole.TextAlignmentRole and col == self.COL_SIZE:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        return None

    def _text(self, col, task) -> str:
        if col == self.COL_FILENAME:
            return task.file.content_filename
        if col == self.COL_COURSE:
            return task.course.fullname
        if col == self.COL_STATUS:
            return self._state(task)[0]
        if col == self.COL_SIZE:
            total = self._total_bytes(task)
            return size_text(total) if total > 0 else self.tr('unknown size')
        return self.tr('Skip') if self._is_running(task) else ''

    def _state(self, task) -> tuple[str, str, str]:
        "The word, the icon and the colour."
        state = task.status.state
        if state == TaskState.FINISHED:
            return self.tr('Done'), 'circle-check', 'success'
        if task.status.skip_requested:
            return self.tr('Skipped'), 'skip-forward', 'muted'
        if state == TaskState.FAILED:
            return self.tr('Failed'), 'circle-x', 'error'
        if state == TaskState.NOT_AVAILABLE:
            return self.tr('Not available'), 'circle-alert', 'warning'
        if state == TaskState.STARTED:
            return self.tr('Downloading'), 'download', 'info'
        return self.tr('Waiting'), 'clock', 'muted'

    @staticmethod
    def _is_running(task) -> bool:
        return task.status.state == TaskState.STARTED and not task.status.skip_requested

    @staticmethod
    def _total_bytes(task) -> int:
        return task.file.content_filesize + task.status.external_total_size

    def _percent(self, task) -> int | None:
        total = self._total_bytes(task)
        return min(100, int(task.status.bytes_downloaded * 100 / total)) if total > 0 else None

    def get_task(self, row: int):
        """Return the task at the given row, or None."""
        if 0 <= row < len(self._tasks):
            return self._tasks[row]
        return None
