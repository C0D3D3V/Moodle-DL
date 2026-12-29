import sqlite3
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QHeaderView, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from moodle_dl.config import ConfigHelper
from moodle_dl.core.run_lock import RunLockedError, check_that_no_run_is_going_on, run_lock
from moodle_dl.core.session import Session
from moodle_dl.error_text import describe_error
from moodle_dl.gui.accessibility import show_full_text
from moodle_dl.gui.dialogs.go_on_anyway import (
    CanNotGoOnError,
    doubt_about_the_other_run,
    go_on_anyway_button,
    make_folder_free,
)
from moodle_dl.gui.i18n import key_text
from moodle_dl.gui.later import call_later
from moodle_dl.gui.theme import SPACE, SPACE_LARGE, current_theme, icon_size, scaled_font
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.file_table import SELECT_ALL_KEY
from moodle_dl.gui.widgets.forms import button, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import LoadStoredFilesWorker
from moodle_dl.types import Course, File

# How the width is shared by the name, the section and the folder.
_SHARES_OF_THE_COLUMNS = (9, 4, 7)


class _FileTree(QTreeWidget):
    "The line of a course has another ground than those of its files."

    def drawRow(self, painter, option, index) -> None:
        if not index.parent().isValid():
            painter.fillRect(option.rect, QColor(current_theme().colors.background))
        super().drawRow(painter, option, index)


class StoredFilesDialog(QDialog):
    """
    Lists files of the database by course, and does one action with the ticked ones.

    A subclass says which files, and what the action does.
    """

    # The next scan has another result.
    files_changed = Signal()

    # A function of core/archive.py. No method, because a worker must not hold a reference to the dialog.
    load_files: Callable[[Session], list[Course]]

    def __init__(
        self, config: ConfigHelper, opts, parent, title: str, explanation: str, action_btn: QPushButton
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.opts = opts
        self._workers = WorkerSlot(self)
        self._is_count_planned = False
        self._is_sharing_width = False
        self._has_width_of_the_user = False
        self.action_btn = action_btn
        self.setWindowTitle(title)
        self.setMinimumSize(480, 360)
        letter = self.fontMetrics().averageCharWidth()
        self.resize(max(720, min(95 * letter, 1100)), max(520, 30 * self.fontMetrics().height()))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE)
        layout.addWidget(text_label(title, 'headline'))
        layout.addWidget(text_label(explanation))
        self.status_label = Message()
        layout.addWidget(self.status_label)
        self.go_on_btn = go_on_anyway_button()
        self.go_on_btn.clicked.connect(self._on_go_on_anyway)
        self.go_on_btn.hide()
        layout.addWidget(self.go_on_btn, 0, Qt.AlignmentFlag.AlignLeft)

        tools = FlowRow()
        self.tick_all_btn = button('tick_all_files', self.tr('Tick all'))
        self.tick_all_btn.clicked.connect(lambda: self._tick_all(True))
        self.tick_none_btn = button('tick_no_file', self.tr('Tick none'))
        self.tick_none_btn.clicked.connect(lambda: self._tick_all(False))
        for tool in (self.tick_all_btn, self.tick_none_btn):
            tools.add(tool)
        layout.addWidget(tools)

        self.tree = _FileTree()
        self.tree.setAccessibleName(title)
        self.tree.setObjectName('stored_files')
        self.tree.setAccessibleDescription(
            self.tr('Space ticks a file, or all files of a course. {} ticks all.').format(key_text(SELECT_ALL_KEY))
        )
        self.tree.setHeaderLabels([self.tr('Name'), self.tr('Section'), self.tr('Folder')])
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.tree.setIndentation(icon_size() + 2)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tree.header().sectionResized.connect(self._keep_width_of_the_user)
        self.tree.itemChanged.connect(self._plan_count)
        self.tree.currentItemChanged.connect(self._show_full_path)
        QShortcut(QKeySequence.StandardKey.SelectAll, self.tree).activated.connect(lambda: self._tick_all(True))
        layout.addWidget(self.tree, 1)

        buttons = FlowRow()
        self.refresh_btn = button('refresh', self.tr('Refresh'), 'refresh-cw')
        self.refresh_btn.clicked.connect(self._load_files)
        buttons.add(self.refresh_btn)
        self.action_btn.clicked.connect(self._on_action)
        buttons.add_at_the_right(self.action_btn)
        self.close_btn = button('close', self.tr('Close'))
        self.close_btn.clicked.connect(self.accept)
        buttons.add_at_the_right(self.close_btn)
        layout.addWidget(buttons)
        self._load_files()
        self.tree.setFocus()

    def show_number_of_files(self, number: int) -> None:
        raise NotImplementedError

    def action_text(self, ticked_files: int) -> str:
        raise NotImplementedError

    def confirm_action(self, number_of_files: int) -> bool:
        raise NotImplementedError

    def do_action(self, session: Session, files: list[File]) -> None:
        "Is called while no other run uses the folder."
        raise NotImplementedError

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        call_later(self, self._share_width)

    def _keep_width_of_the_user(self, column: int, _old_width: int, _new_width: int) -> None:
        # The last column also changes with the size of the dialog.
        if not self._is_sharing_width and column < len(_SHARES_OF_THE_COLUMNS) - 1:
            self._has_width_of_the_user = True

    def _share_width(self) -> None:
        if self._has_width_of_the_user:
            return
        self._is_sharing_width = True
        width = self.tree.viewport().width()
        # The last column takes the rest.
        for column, share in enumerate(_SHARES_OF_THE_COLUMNS[:-1]):
            self.tree.setColumnWidth(column, width * share // sum(_SHARES_OF_THE_COLUMNS))
        self._is_sharing_width = False

    def _load_files(self) -> None:
        self.go_on_btn.hide()
        self.tree.clear()
        self._show_ticks()
        self.refresh_btn.setEnabled(False)
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self.status_label.show_text(self.tr('The files are loading...'), 'info')
        self._workers.start(
            LoadStoredFilesWorker(Session(self.opts, self.config), self.load_files),
            {'files_fetched': self._on_files_fetched, 'error_occurred': self._on_error},
        )

    def _on_files_fetched(self, courses: list) -> None:
        self.refresh_btn.setEnabled(True)
        self.unsetCursor()
        self.tree.clear()
        for course in courses:
            course_item = QTreeWidgetItem([course.fullname])
            course_item.setFlags(course_item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate)
            course_item.setCheckState(0, Qt.CheckState.Unchecked)
            for file in course.files:
                path = file.saved_to or ''
                # The name on the disk, because an old version can have another one than on Moodle.
                name = Path(path).name or file.content_filename
                texts = [name, file.section_name or '', str(Path(path).parent) if path else '']
                file_item = QTreeWidgetItem(texts)
                for column, tip in enumerate((texts[0], texts[1], path)):
                    file_item.setToolTip(column, tip)
                file_item.setFont(0, scaled_font(1, bold=True))
                file_item.setData(0, Qt.ItemDataRole.UserRole, file)
                file_item.setCheckState(0, Qt.CheckState.Unchecked)
                course_item.addChild(file_item)
            self.tree.addTopLevelItem(course_item)
            course_item.setExpanded(True)
            course_item.setFirstColumnSpanned(True)
            course_item.setFont(0, scaled_font(1, bold=True))
        self._share_width()
        self._show_ticks()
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

    def _tick_all(self, is_ticked: bool) -> None:
        for course_item in self._course_items():
            course_item.setCheckState(0, Qt.CheckState.Checked if is_ticked else Qt.CheckState.Unchecked)

    def _show_full_path(self, current: QTreeWidgetItem | None, _previous) -> None:
        "The columns shorten the names, and the mouse finds the whole path in a tooltip."
        if current is not None and current.toolTip(2) and self.tree.hasFocus():
            show_full_text(self.tree.viewport(), self.tree.visualItemRect(current), current.toolTip(2))

    def _plan_count(self, *_changed) -> None:
        "A tick on a course changes each of its files, so the ticks are counted once after all changes."
        if not self._is_count_planned:
            self._is_count_planned = True
            call_later(self, self._show_ticks)

    def _show_ticks(self) -> None:
        self._is_count_planned = False
        number = len(self._ticked_files())
        self.action_btn.setEnabled(number > 0)
        self.action_btn.setText(self.action_text(number))
        has_files = self.tree.topLevelItemCount() > 0
        self.tick_all_btn.setEnabled(has_files)
        self.tick_none_btn.setEnabled(number > 0)

    def _on_action(self) -> None:
        files = self._ticked_files()
        if not files:
            return
        self.go_on_btn.hide()
        session = Session(self.opts, self.config)
        try:
            # Nobody should answer a question and read afterwards that it does not work.
            check_that_no_run_is_going_on(session)
            if not self.confirm_action(len(files)):
                return
            with run_lock(session):
                self.do_action(session, files)
        except RunLockedError as error:
            self._show_that_another_run_works(doubt_about_the_other_run(error), can_go_on=error.leftover is not None)
            return
        except (OSError, sqlite3.Error) as error:
            self.status_label.show_text(describe_error(error), 'error')
            return
        self.files_changed.emit()
        self._load_files()

    def _show_that_another_run_works(self, doubt: str, can_go_on: bool) -> None:
        text = self.tr(
            'Moodle-DL is working in this folder right now. Try again when it has finished. Nothing was changed.'
        )
        self.status_label.show_text(f'{text} {doubt}'.strip(), 'warning')
        self.go_on_btn.setVisible(can_go_on)

    def _on_go_on_anyway(self) -> None:
        try:
            is_wanted = make_folder_free(self, Session(self.opts, self.config), self.tr('Cancel'))
        except CanNotGoOnError as error:
            self._show_that_another_run_works(str(error), can_go_on=True)
            return
        self.action_btn.setFocus()
        if is_wanted:
            self.go_on_btn.hide()
            self.status_label.clear()
            self._on_action()
