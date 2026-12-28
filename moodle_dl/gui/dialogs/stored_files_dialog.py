from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QHeaderView, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from moodle_dl.config import ConfigHelper
from moodle_dl.gui.accessibility import show_full_text
from moodle_dl.gui.theme import SPACE, SPACE_LARGE
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import button, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import AsyncWorker
from moodle_dl.types import File


class StoredFilesDialog(QDialog):
    """
    Lists files of the database by course, and does one action with the ticked ones.

    A subclass says which files, and what the action does.
    """

    # The next scan has another result.
    files_changed = Signal()

    def __init__(self, config: ConfigHelper, opts, parent, title: str, explanation: str, action_btn) -> None:
        super().__init__(parent)
        self.config = config
        self.opts = opts
        self._workers = WorkerSlot(self)
        self.delete_btn = action_btn
        self.setWindowTitle(title)
        self.setMinimumSize(480, 360)
        letter = self.fontMetrics().averageCharWidth()
        self.resize(max(720, min(95 * letter, 1100)), max(520, 30 * self.fontMetrics().height()))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE)
        layout.addWidget(text_label(explanation))
        self.status_label = Message()
        layout.addWidget(self.status_label)

        self.tree = QTreeWidget()
        self.tree.setAccessibleName(title)
        self.tree.setObjectName('stored_files')
        self.tree.setAccessibleDescription(self.tr('Space ticks a file, or all files of a course. Ctrl+A ticks all.'))
        self.tree.setHeaderLabels([self.tr('Name'), self.tr('Section'), self.tr('Path')])
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tree.itemChanged.connect(self._on_ticks_changed)
        self.tree.currentItemChanged.connect(self._show_full_path)
        QShortcut(QKeySequence.StandardKey.SelectAll, self.tree).activated.connect(self._tick_all)
        layout.addWidget(self.tree, 1)

        buttons = FlowRow(pushed_right=True)
        self.refresh_btn = button('refresh', self.tr('Refresh'), 'refresh-cw')
        self.refresh_btn.clicked.connect(self._load_files)
        buttons.add(self.refresh_btn)
        self.delete_btn.setEnabled(False)
        self.delete_btn.clicked.connect(self._on_delete_selected)
        buttons.add(self.delete_btn)
        self.close_btn = button('close', self.tr('Close'))
        self.close_btn.clicked.connect(self.accept)
        buttons.add(self.close_btn)
        layout.addWidget(buttons)
        self._on_ticks_changed()
        self._load_files()

    def fetch_worker(self) -> AsyncWorker:
        "A worker with the signal files_fetched."
        raise NotImplementedError

    def show_number_of_files(self, number: int) -> None:
        raise NotImplementedError

    def action_text(self, ticked_files: int) -> str:
        raise NotImplementedError

    def confirm_and_do_action(self, files: list[File]) -> bool:
        "@return: False if the user did not want it."
        raise NotImplementedError

    def _load_files(self) -> None:
        self.tree.clear()
        self.refresh_btn.setEnabled(False)
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self.status_label.show_text(self.tr('The files are loading...'), 'info')
        self._workers.start(
            self.fetch_worker(), {'files_fetched': self._on_files_fetched, 'error_occurred': self._on_error}
        )

    def _on_files_fetched(self, courses: list) -> None:
        self.refresh_btn.setEnabled(True)
        self.unsetCursor()
        self.tree.clear()
        # Every new item would count the ticks again.
        self.tree.blockSignals(True)
        for course in courses:
            course_item = QTreeWidgetItem([course.fullname])
            course_item.setFlags(course_item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate)
            course_item.setCheckState(0, Qt.CheckState.Unchecked)
            for file in course.files:
                texts = [file.content_filename, file.section_name or '', file.saved_to or '']
                file_item = QTreeWidgetItem(texts)
                for column, text in enumerate(texts):
                    file_item.setToolTip(column, text)
                file_item.setData(0, Qt.ItemDataRole.UserRole, file)
                file_item.setCheckState(0, Qt.CheckState.Unchecked)
                course_item.addChild(file_item)
            self.tree.addTopLevelItem(course_item)
            course_item.setExpanded(True)
            course_item.setFirstColumnSpanned(True)
        self.tree.blockSignals(False)
        self._on_ticks_changed()
        self.show_number_of_files(sum(len(course.files) for course in courses))

    def _on_error(self, error_msg: str) -> None:
        self.refresh_btn.setEnabled(True)
        self.unsetCursor()
        self.status_label.show_text(self.tr('The files could not be loaded: {}').format(error_msg), 'error')

    def _course_items(self) -> list[QTreeWidgetItem]:
        return [self.tree.topLevelItem(number) for number in range(self.tree.topLevelItemCount())]

    def _ticked_files(self) -> list[File]:
        items = [course.child(number) for course in self._course_items() for number in range(course.childCount())]
        return [item.data(0, Qt.ItemDataRole.UserRole) for item in items if item.checkState(0) == Qt.CheckState.Checked]

    def _tick_all(self) -> None:
        for course_item in self._course_items():
            course_item.setCheckState(0, Qt.CheckState.Checked)

    def _show_full_path(self, current: QTreeWidgetItem | None, _previous) -> None:
        "The columns shorten the names, and the mouse finds the whole path in a tooltip."
        if current is not None and current.text(2) and self.tree.hasFocus():
            show_full_text(self.tree.viewport(), self.tree.visualItemRect(current).bottomLeft(), current.text(2))

    def _on_ticks_changed(self, *_changed) -> None:
        number = len(self._ticked_files())
        self.delete_btn.setEnabled(number > 0)
        self.delete_btn.setText(self.action_text(number))

    def _on_delete_selected(self) -> None:
        files = self._ticked_files()
        if files and self.confirm_and_do_action(files):
            self.files_changed.emit()
            self._load_files()
