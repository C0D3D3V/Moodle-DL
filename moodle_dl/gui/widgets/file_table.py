"""A list of files on the Download page. Painted, because a list can have thousands of files."""

from dataclasses import dataclass
from enum import Enum, auto

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyledItemDelegate, QTableView

from moodle_dl.gui.accessibility import show_full_text
from moodle_dl.gui.i18n import key_text, size_text
from moodle_dl.gui.icon_loader import icon_pixmap
from moodle_dl.gui.theme import SPACE_SMALL, current_theme, icon_size, scaled_font, tick_size

_MARGIN = 9
_BAR_HEIGHT = 8
_MIN_BUTTON_HEIGHT = 26
_PERCENT_WIDTH_SAMPLE = '100 %'
_LETTERS_OF_A_NAME = 30

SELECT_ALL_KEY = 'Ctrl+A'

FILE_ROW_ROLE = Qt.ItemDataRole.UserRole + 1


@dataclass(frozen=True)
class FileRow:
    "What the table shows of one file."

    name: str
    course: str
    # 0 if Moodle does not tell a usable size.
    size_bytes: int
    state: str
    state_icon: str
    # A field of `theme.Colors`
    state_color: str
    state_details: str = ''
    percent: int | None = None
    # None if the file can not be ticked.
    is_ticked: bool | None = None
    # What Space does with this file in place of ticking it, empty if nothing.
    action: str = ''
    is_crossed_out: bool = False


class FileTableModel(QAbstractTableModel):
    "The columns of all lists of files. A subclass has the rows, and hides the columns it does not use."

    COL_SELECT = 0
    COL_FILENAME = 1
    COL_COURSE = 2
    COL_SIZE = 3
    COL_STATUS = 4
    COL_ACTION = 5
    COLUMN_COUNT = 6

    hidden_columns: frozenset[int] = frozenset()

    def file_row(self, row: int) -> FileRow:
        raise NotImplementedError

    def tick_all(self) -> None:
        "Only for a list whose files can be ticked."

    def possible_states(self) -> list[str]:
        "The longest one decides how wide the column is."
        raise NotImplementedError

    def headers(self) -> dict[int, str]:
        return {
            self.COL_SELECT: self.tr('Skip?'),
            self.COL_FILENAME: self.tr('File'),
            self.COL_COURSE: self.tr('Course'),
            self.COL_SIZE: self.tr('Size'),
            self.COL_STATUS: self.tr('State'),
            self.COL_ACTION: '',
        }

    def size_of(self, file_row: FileRow) -> str:
        return size_text(file_row.size_bytes) if file_row.size_bytes else self.unknown_size_text()

    def unknown_size_text(self) -> str:
        return self.tr('unknown size')

    def short_action(self) -> str:
        return self.tr('Skip')

    def columnCount(self, parent=QModelIndex()) -> int:
        return self.COLUMN_COUNT

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.headers()[section]
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return self._alignment(section)
        if role == Qt.ItemDataRole.ToolTipRole and section == self.COL_SELECT:
            return self.tr('{} ticks all files').format(key_text(SELECT_ALL_KEY))
        return None

    def _alignment(self, column: int) -> Qt.AlignmentFlag:
        horizontal = Qt.AlignmentFlag.AlignRight if column == self.COL_SIZE else Qt.AlignmentFlag.AlignLeft
        return horizontal | Qt.AlignmentFlag.AlignVCenter

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= self.rowCount():
            return None
        file_row = self.file_row(index.row())
        column = index.column()
        if role == FILE_ROW_ROLE:
            return file_row
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(column, file_row)
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == self.COL_STATUS and file_row.state_details:
                return file_row.state_details
            if file_row.action and column in (self.COL_SELECT, self.COL_ACTION):
                return file_row.action
            return self._text(column, file_row) or None
        if role == Qt.ItemDataRole.AccessibleTextRole:
            return self._spoken_text(column, file_row)
        if role == Qt.ItemDataRole.CheckStateRole and column == self.COL_SELECT and file_row.is_ticked is not None:
            return Qt.CheckState.Checked if file_row.is_ticked else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return self._alignment(column)
        return None

    def _text(self, column: int, file_row: FileRow) -> str:
        return {
            self.COL_FILENAME: file_row.name,
            self.COL_COURSE: file_row.course,
            self.COL_SIZE: self.size_of(file_row),
            self.COL_STATUS: file_row.state,
            self.COL_ACTION: self.short_action() if file_row.action else '',
        }.get(column, '')

    def _spoken_text(self, column: int, file_row: FileRow) -> str:
        if column == self.COL_FILENAME:
            # The other columns can be hidden, and a screen reader reads this cell first.
            return f'{file_row.name}, {file_row.course}, {self.size_of(file_row)}, {self._spoken_state(file_row)}'
        if column == self.COL_STATUS:
            return self._spoken_state(file_row)
        if column == self.COL_SELECT:
            return file_row.action or self.tr('Skip {}').format(file_row.name)
        if column == self.COL_ACTION:
            return file_row.action
        return self._text(column, file_row)

    @staticmethod
    def _spoken_state(file_row: FileRow) -> str:
        return file_row.state if file_row.percent is None else f'{file_row.state}, {file_row.percent} %'

    def flags(self, index):
        flags = super().flags(index)
        if index.data(Qt.ItemDataRole.CheckStateRole) is not None:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags


class _Room(Enum):
    "How much of a file has a column of its own."

    ALL_COLUMNS = auto()
    # Course and size stand below the name.
    TWO_LINES = auto()
    # The state stands below the name too.
    THREE_LINES = auto()


class FileTable(QTableView):
    """
    Space ticks the current file, or does the action of its row: skip a running download, or stop skipping a file.
    """

    row_action_requested = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.room = _Room.ALL_COLUMNS
        # The buttons of the rows are icons without a word.
        self.has_short_actions = False
        # The current file has a frame. A selection would only paint over the colours of the row.
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setShowGrid(False)
        self.setTabKeyNavigation(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalHeader().hide()
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header = self.horizontalHeader()
        header.setSectionsClickable(False)
        header.setHighlightSections(False)
        header.setMinimumSectionSize(24)
        self.setItemDelegate(_CellDelegate(self))
        self.clicked.connect(self._on_clicked)
        current_theme().changed.connect(self._fit)

    def show_model(self, model: FileTableModel) -> None:
        if self.model() is not model:
            self.setModel(model)
        self._fit()

    def _fit(self) -> None:
        model = self.model()
        if model is None:
            return
        metrics = QFontMetrics(scaled_font(1, bold=True))
        letter = metrics.averageCharWidth()
        viewport_width = self.viewport().width()

        def width_of(texts: list[str]) -> int:
            return max(metrics.horizontalAdvance(text) for text in texts) + 2 * _MARGIN

        action_width = width_of([model.short_action()]) + 2 * _MARGIN
        widths = {
            model.COL_SELECT: width_of([model.headers()[model.COL_SELECT]]),
            model.COL_SIZE: width_of([size_text(1023 * 1024**2), model.unknown_size_text()]),
            model.COL_STATUS: width_of(model.possible_states()) + icon_size() + SPACE_SMALL,
            model.COL_ACTION: action_width,
        }
        fixed = {column: width for column, width in widths.items() if column not in model.hidden_columns}
        room_for_names = viewport_width - sum(fixed.values())
        hidden = set(model.hidden_columns)
        icon_column = tick_size() + 2 * _MARGIN
        # The word on the button goes first, then the columns.
        self.has_short_actions = False
        needed_for_all, needed_for_two_lines = 2 * _LETTERS_OF_A_NAME * letter, _LETTERS_OF_A_NAME * letter
        if model.COL_ACTION in fixed and room_for_names < needed_for_all:
            room_with_icons = room_for_names + action_width - icon_column
            is_word_no_help = room_for_names + fixed[model.COL_SIZE] < needed_for_two_lines
            if room_with_icons >= needed_for_all or is_word_no_help:
                self.has_short_actions = True
                fixed[model.COL_ACTION] = icon_column
                room_for_names = room_with_icons
        if room_for_names >= needed_for_all:
            self.room = _Room.ALL_COLUMNS
            fixed[model.COL_COURSE] = room_for_names * 2 // 5
        elif room_for_names + fixed.pop(model.COL_SIZE) >= needed_for_two_lines:
            self.room = _Room.TWO_LINES
            hidden |= {model.COL_COURSE, model.COL_SIZE}
        else:
            self.room = _Room.THREE_LINES
            hidden |= {model.COL_COURSE, model.COL_SIZE, model.COL_STATUS}
            fixed.pop(model.COL_STATUS)
            fixed = dict.fromkeys(fixed, icon_column)
        # Its long words would take the width from the names. The sentence above the list says what a tick does.
        self.horizontalHeader().setHidden(self.room == _Room.THREE_LINES)
        lines = 3 if self.room == _Room.THREE_LINES else 2
        row_height = max(lines * metrics.height() + 14, 40)
        self.verticalHeader().setDefaultSectionSize(row_height)
        self.setMinimumHeight(3 * row_height)
        fixed[model.COL_FILENAME] = viewport_width - sum(fixed.values())
        for column in range(model.columnCount()):
            self.setColumnHidden(column, column in hidden)
            if column not in hidden:
                self.setColumnWidth(column, fixed[column])

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _on_clicked(self, index: QModelIndex) -> None:
        file_row: FileRow = index.data(FILE_ROW_ROLE)
        model = self.model()
        action_column = model.COL_SELECT if model.COL_ACTION in model.hidden_columns else model.COL_ACTION
        if file_row.action and index.column() == action_column:
            self.row_action_requested.emit(index.row())
        elif index.column() == model.COL_SELECT and file_row.is_ticked is not None:
            self._toggle(index)

    def _toggle(self, index: QModelIndex) -> None:
        is_ticked = index.data(FILE_ROW_ROLE).is_ticked
        state = Qt.CheckState.Unchecked if is_ticked else Qt.CheckState.Checked
        self.model().setData(index.siblingAtColumn(self.model().COL_SELECT), state, Qt.ItemDataRole.CheckStateRole)
        self.viewport().update()

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.StandardKey.SelectAll):
            self.model().tick_all()
            self.viewport().update()
            return
        index = self.currentIndex()
        if event.key() != Qt.Key.Key_Space or not index.isValid():
            super().keyPressEvent(event)
            return
        file_row: FileRow = index.data(FILE_ROW_ROLE)
        if file_row.action:
            self.row_action_requested.emit(index.row())
        elif file_row.is_ticked is not None:
            self._toggle(index)

    def currentChanged(self, current: QModelIndex, previous: QModelIndex) -> None:
        super().currentChanged(current, previous)
        self.viewport().update()
        if self.hasFocus() and current.isValid() and current.data(FILE_ROW_ROLE) is not None:
            self._show_full_name(current)

    def _show_full_name(self, current: QModelIndex) -> None:
        "The mouse finds a shortened name in the tooltip, so the keyboard gets the tooltip too."
        name_cell = current.siblingAtColumn(self.model().COL_FILENAME)
        file_row: FileRow = current.data(FILE_ROW_ROLE)
        rect = self.visualRect(name_cell)
        texts = {file_row.name: scaled_font(1, bold=True), details_of(self.model(), file_row): scaled_font(0.93)}
        room = rect.width() - 2 * _MARGIN
        if any(QFontMetrics(font).horizontalAdvance(text) > room for text, font in texts.items()):
            show_full_text(self.viewport(), rect, '\n'.join(texts))

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.viewport().update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.viewport().update()


def details_of(model: FileTableModel, file_row: FileRow) -> str:
    return f'{file_row.course}, {model.size_of(file_row)}'


class _CellDelegate(QStyledItemDelegate):
    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        view: FileTable = self.parent()
        model: FileTableModel = index.model()
        file_row: FileRow = index.data(FILE_ROW_ROLE)
        column = index.column()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._paint_row(painter, option.rect, index, view, file_row)
        rect = option.rect.adjusted(_MARGIN, 0, -_MARGIN, 0)
        if column == model.COL_STATUS:
            self._paint_state(painter, rect, view, file_row)
        elif column == model.COL_SELECT:
            self._paint_tick(painter, rect, view, file_row)
        elif column == model.COL_ACTION:
            self._paint_action(painter, rect, view, file_row, index.data())
        elif column == model.COL_FILENAME:
            self._paint_name(painter, rect, view, model, file_row)
        else:
            color = 'muted' if file_row.is_crossed_out else 'ink'
            self._paint_text(painter, rect, index.data(), scaled_font(1), color, model._alignment(column))
        painter.restore()

    def editorEvent(self, *_args) -> bool:
        "The view handles clicks, because the default expects the tick at another place."
        return False

    def sizeHint(self, option, index) -> QSize:
        return QSize(option.rect.width(), self.parent().verticalHeader().defaultSectionSize())

    @staticmethod
    def _paint_row(painter, rect: QRect, index, view, file_row: FileRow) -> None:
        colors = current_theme().colors
        painter.fillRect(rect, QColor(colors.soft if file_row.is_ticked else colors.surface))
        painter.fillRect(rect.adjusted(0, rect.height() - 1, 0, 0), QColor(colors.line))
        if view.hasFocus() and index.row() == view.currentIndex().row():
            focus = QColor(colors.focus)
            painter.fillRect(rect.adjusted(0, 0, 0, 2 - rect.height()), focus)
            painter.fillRect(rect.adjusted(0, rect.height() - 2, 0, 0), focus)
            if view.columnViewportPosition(index.column()) <= 0:
                painter.fillRect(rect.adjusted(0, 0, 2 - rect.width(), 0), focus)
            if rect.right() >= view.viewport().width() - 3:
                painter.fillRect(rect.adjusted(rect.width() - 2, 0, 0, 0), focus)

    @staticmethod
    def _paint_text(painter, rect: QRect, text: str, font: QFont, color: str, alignment) -> None:
        painter.setFont(font)
        painter.setPen(QColor(getattr(current_theme().colors, color)))
        elided = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, rect.width())
        painter.drawText(rect, int(alignment), elided)

    def _paint_name(self, painter, rect: QRect, view, model, file_row: FileRow) -> None:
        font = _bold_font()
        font.setStrikeOut(file_row.is_crossed_out)
        color = 'muted' if file_row.is_crossed_out else 'ink'
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        if view.room == _Room.ALL_COLUMNS:
            self._paint_text(painter, rect, file_row.name, font, color, left)
            return
        number_of_lines = 3 if view.room == _Room.THREE_LINES else 2
        height = (rect.height() - 10) // number_of_lines
        lines = [QRect(rect.x(), rect.y() + 5 + number * height, rect.width(), height) for number in range(3)]
        self._paint_text(painter, lines[0], file_row.name, font, color, left)
        self._paint_text(painter, lines[1], details_of(model, file_row), scaled_font(0.93), 'muted', left)
        if view.room == _Room.THREE_LINES:
            state = file_row.state if file_row.percent is None else f'{file_row.state} {file_row.percent} %'
            self._paint_icon_and_word(painter, lines[2], view, file_row, state)

    @staticmethod
    def _paint_icon_and_word(painter, rect: QRect, view, file_row: FileRow, word: str) -> None:
        color = getattr(current_theme().colors, file_row.state_color)
        size = icon_size() - 1
        pixmap = icon_pixmap(file_row.state_icon, color, size, view.devicePixelRatioF())
        painter.drawPixmap(rect.x(), rect.y() + (rect.height() - size) // 2, pixmap)
        text_rect = rect.adjusted(icon_size() + SPACE_SMALL, 0, 0, 0)
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        _CellDelegate._paint_text(painter, text_rect, word, _bold_font(), file_row.state_color, left)

    def _paint_state(self, painter, rect: QRect, view, file_row: FileRow) -> None:
        colors = current_theme().colors
        word_rect = QRect(rect)
        if file_row.percent is not None:
            word_rect.setHeight(rect.height() * 3 // 5)
        self._paint_icon_and_word(painter, word_rect, view, file_row, file_row.state)
        if file_row.percent is None:
            return
        painter.setFont(scaled_font(0.93))
        percent_width = painter.fontMetrics().horizontalAdvance(_PERCENT_WIDTH_SAMPLE)
        below = QRect(rect.x(), word_rect.bottom() - 2, rect.width(), rect.bottom() - word_rect.bottom())
        painter.setPen(QColor(colors.ink))
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        painter.drawText(below, int(right), f'{file_row.percent} %')
        frame = QRectF(below.x() + 0.5, below.center().y() - _BAR_HEIGHT / 2 + 0.5, 0, _BAR_HEIGHT)
        frame.setWidth(max(0, below.width() - percent_width - SPACE_SMALL))
        filled = QRectF(frame.x(), frame.y(), frame.width() * file_row.percent / 100, frame.height())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(colors.accent))
        painter.drawRoundedRect(filled, 3, 3)
        painter.setPen(QPen(QColor(colors.control), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(frame, 3, 3)

    @staticmethod
    def _paint_action(painter, rect: QRect, view, file_row: FileRow, word: str) -> None:
        if not file_row.action:
            return
        colors = current_theme().colors
        if view.has_short_actions:
            _paint_icon(painter, rect, view, 'skip-forward', colors.accent)
            return
        height = max(_MIN_BUTTON_HEIGHT, view.fontMetrics().height() + 8)
        button = QRectF(rect.x() + 0.5, rect.center().y() - height / 2 + 0.5, rect.width() - 1, height - 1)
        painter.setPen(QPen(QColor(colors.control), 1))
        painter.setBrush(QColor(colors.surface))
        painter.drawRoundedRect(button, 6, 6)
        _CellDelegate._paint_text(painter, button.toRect(), word, _bold_font(), 'ink', Qt.AlignmentFlag.AlignCenter)

    @staticmethod
    def _paint_tick(painter, rect: QRect, view, file_row: FileRow) -> None:
        colors = current_theme().colors
        if file_row.is_ticked is None:
            if file_row.action:
                _paint_icon(painter, rect, view, 'undo-2', colors.accent)
            return
        size = tick_size()
        box = QRectF(rect.x() + 1, rect.center().y() - size / 2 + 1, size - 2, size - 2)
        color = QColor(colors.accent if file_row.is_ticked else colors.control)
        painter.setPen(QPen(color, 2))
        painter.setBrush(color if file_row.is_ticked else QColor(colors.surface))
        painter.drawRoundedRect(box, 4, 4)
        if file_row.is_ticked:
            tick = icon_pixmap(f'{colors.pictures}/check', '', size - 6, view.devicePixelRatioF())
            painter.drawPixmap(round(box.x()) + 2, round(box.y()) + 2, tick)


def _bold_font() -> QFont:
    font = scaled_font(1)
    font.setWeight(QFont.Weight.DemiBold)
    return font


def _paint_icon(painter, rect: QRect, view, name: str, color: str) -> None:
    size = tick_size()
    painter.drawPixmap(
        rect.x(), rect.center().y() - size // 2, icon_pixmap(name, color, size, view.devicePixelRatioF())
    )
