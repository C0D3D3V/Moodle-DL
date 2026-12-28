from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QDialog, QHeaderView, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from moodle_dl.config import ConfigHelper
from moodle_dl.gui.theme import SPACE, SPACE_LARGE
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import button, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.workers import AsyncWorker
from moodle_dl.types import File


class StoredFilesDialog(QDialog):
    """
    Lists files of the database by course, and does one action with the selected ones.

    A subclass says which files, and what the action does.
    """

    def __init__(self, config: ConfigHelper, opts, parent, title: str, explanation: str, action_btn) -> None:
        super().__init__(parent)
        self.config = config
        self.opts = opts
        self._worker = None
        self.delete_btn = action_btn
        self.setWindowTitle(title)
        self.setMinimumSize(480, 360)
        self.resize(720, 520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE)
        layout.addWidget(text_label(explanation))
        self.status_label = Message()
        layout.addWidget(self.status_label)

        self.tree = QTreeWidget()
        self.tree.setAccessibleName(title)
        self.tree.setAccessibleDescription(self.tr('Space selects a file. Hold Ctrl to select more than one.'))
        self.tree.setHeaderLabels([self.tr('Name'), self.tr('Section'), self.tr('Path')])
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tree.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self.tree, 1)

        buttons = FlowRow()
        self.refresh_btn = button(self.tr('Refresh'), 'refresh-cw')
        self.refresh_btn.clicked.connect(self._load_files)
        buttons.add(self.refresh_btn)
        self.delete_btn.setEnabled(False)
        self.delete_btn.clicked.connect(self._on_delete_selected)
        buttons.add(self.delete_btn)
        self.close_btn = button(self.tr('Close'))
        self.close_btn.clicked.connect(self.accept)
        buttons.add(self.close_btn)
        layout.addWidget(buttons)
        self._on_selection_changed()
        self._load_files()

    def fetch_worker(self) -> AsyncWorker:
        "A worker with the signal files_fetched."
        raise NotImplementedError

    def show_number_of_files(self, number: int) -> None:
        raise NotImplementedError

    def action_text(self, selected_files: int) -> str:
        raise NotImplementedError

    def confirm_and_do_action(self, files: list[File]) -> bool:
        "@return: False if the user did not want it."
        raise NotImplementedError

    def _load_files(self) -> None:
        self.tree.clear()
        self.refresh_btn.setEnabled(False)
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self.status_label.show_text(self.tr('The files are loading...'), 'info')
        self._worker = self.fetch_worker()
        self._worker.files_fetched.connect(self._on_files_fetched)
        self._worker.error_occurred.connect(self._on_error)
        self._worker.start()

    def _on_files_fetched(self, courses: list) -> None:
        self.refresh_btn.setEnabled(True)
        self.unsetCursor()
        self.tree.clear()
        for course in courses:
            course_item = QTreeWidgetItem([course.fullname])
            course_item.setFlags(course_item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            for file in course.files:
                texts = [file.content_filename, file.section_name or '', file.saved_to or '']
                file_item = QTreeWidgetItem(texts)
                for column, text in enumerate(texts):
                    file_item.setToolTip(column, text)
                file_item.setData(0, Qt.ItemDataRole.UserRole, file)
                course_item.addChild(file_item)
            self.tree.addTopLevelItem(course_item)
            course_item.setExpanded(True)
            course_item.setFirstColumnSpanned(True)
        self.show_number_of_files(sum(len(course.files) for course in courses))

    def _on_error(self, error_msg: str) -> None:
        self.refresh_btn.setEnabled(True)
        self.unsetCursor()
        self.status_label.show_text(self.tr('The files could not be loaded: {}').format(error_msg), 'error')

    def _selected_files(self) -> list[File]:
        files = [item.data(0, Qt.ItemDataRole.UserRole) for item in self.tree.selectedItems()]
        return [file for file in files if file is not None]

    def _on_selection_changed(self) -> None:
        number = len(self._selected_files())
        self.delete_btn.setEnabled(number > 0)
        self.delete_btn.setText(self.action_text(number))

    def _on_delete_selected(self) -> None:
        files = self._selected_files()
        if files and self.confirm_and_do_action(files):
            self._load_files()
