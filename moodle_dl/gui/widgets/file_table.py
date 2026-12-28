"""The list of files on the Download page. Painted, because a list can have thousands of files."""

from PySide6.QtCore import QModelIndex, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyledItemDelegate, QTableView

from moodle_dl.gui.icon_loader import icon_pixmap
from moodle_dl.gui.pages.download_models import (
    DETAILS_ROLE,
    HAS_ACTION_ROLE,
    IS_CROSSED_OUT_ROLE,
    PERCENT_ROLE,
    STATE_COLOR_ROLE,
    STATE_ICON_ROLE,
)
from moodle_dl.gui.theme import SPACE_SMALL, current_theme, icon_size, scaled_font

_MARGIN = 9
_TICK_SIZE = 20
_BAR_HEIGHT = 8
_PERCENT_WIDTH_SAMPLE = '100 %'
# With less room for the names, the course and the size move from their columns into a second line.
_LETTERS_OF_A_NAME = 30


class FileTable(QTableView):
    """
    Space ticks the current file, or does the action of its row: skip a running download, or stop skipping a file.
    """

    row_action_requested = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self._name_column = 0
        self._course_column = 0
        self._tick_column: int | None = None
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setShowGrid(False)
        self.setTabKeyNavigation(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalHeader().hide()
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header = self.horizontalHeader()
        header.setSectionsClickable(False)
        header.setHighlightSections(False)
        header.setMinimumSectionSize(24)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.setItemDelegate(_CellDelegate(self))
        self.clicked.connect(self._on_clicked)
        current_theme().changed.connect(self._fit)

    def show_model(self, model, name_column: int, course_column: int, tick_column: int | None = None) -> None:
        "`model` also has widest_texts()."
        self._name_column = name_column
        self._course_column = course_column
        self._tick_column = tick_column
        if self.model() is not model:
            self.setModel(model)
            for column in range(model.columnCount()):
                self.setColumnHidden(column, False)
        self._fit()

    def is_name_with_details(self, column: int) -> bool:
        return column == self._name_column and self.isColumnHidden(self._course_column)

    def _fit(self) -> None:
        model = self.model()
        if model is None:
            return
        metrics = QFontMetrics(scaled_font(1, bold=True))
        row_height = max(2 * metrics.height() + 14, 40)
        self.verticalHeader().setDefaultSectionSize(row_height)
        self.setMinimumHeight(4 * row_height)
        extra = {model.COL_STATUS: icon_size() + SPACE_SMALL, model.COL_ACTION: 2 * _MARGIN}
        widths = {
            column: max(metrics.horizontalAdvance(text) for text in texts) + 2 * _MARGIN + extra.get(column, 0)
            for column, texts in model.widest_texts().items()
        }
        free_width = self.viewport().width() - sum(widths.values())
        is_narrow = free_width < 2 * _LETTERS_OF_A_NAME * metrics.averageCharWidth()
        for column, width in widths.items():
            self.setColumnWidth(column, width)
        self.setColumnHidden(self._course_column, is_narrow)
        self.setColumnHidden(model.COL_SIZE, is_narrow)
        if is_narrow:
            free_width += widths[model.COL_SIZE]
        course_width = 0 if is_narrow else free_width * 2 // 5
        self.setColumnWidth(self._course_column, course_width)
        self.setColumnWidth(self._name_column, max(free_width - course_width, 20 * metrics.averageCharWidth()))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _on_clicked(self, index: QModelIndex) -> None:
        if index.data(HAS_ACTION_ROLE):
            self.row_action_requested.emit(index.row())
        elif index.column() == self._tick_column:
            self._toggle(index)

    def _toggle(self, index: QModelIndex) -> None:
        is_ticked = index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
        state = Qt.CheckState.Unchecked if is_ticked else Qt.CheckState.Checked
        self.model().setData(index, state, Qt.ItemDataRole.CheckStateRole)
        self.viewport().update()

    def keyPressEvent(self, event) -> None:
        row = self.currentIndex().row()
        if event.key() == Qt.Key.Key_Space and row >= 0:
            cells = [self.model().index(row, column) for column in range(self.model().columnCount())]
            if any(cell.data(HAS_ACTION_ROLE) for cell in cells):
                self.row_action_requested.emit(row)
            elif self._tick_column is not None:
                self._toggle(cells[self._tick_column])
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        if not self.currentIndex().isValid() and self.model() is not None and self.model().rowCount():
            self.setCurrentIndex(self.model().index(0, self._name_column))
        self.viewport().update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.viewport().update()


class _CellDelegate(QStyledItemDelegate):
    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        view: FileTable = self.parent()
        colors = current_theme().colors
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._paint_row(painter, option.rect, index, view, colors)
        rect = option.rect.adjusted(_MARGIN, 0, -_MARGIN, 0)
        if index.data(STATE_ICON_ROLE):
            self._paint_state(painter, rect, index, view, colors)
        elif index.data(HAS_ACTION_ROLE):
            self._paint_action(painter, rect, index, view, colors)
        elif index.data(Qt.ItemDataRole.CheckStateRole) is not None:
            self._paint_tick(painter, rect, index, colors)
        else:
            self._paint_text(painter, rect, index, view, colors)
        painter.restore()

    def editorEvent(self, *_args) -> bool:
        "The view handles clicks, because the default expects the tick at another place."
        return False

    def sizeHint(self, option, index) -> QSize:
        return QSize(option.rect.width(), self.parent().verticalHeader().defaultSectionSize())

    @staticmethod
    def _paint_row(painter, rect: QRect, index, view, colors) -> None:
        is_ticked = (
            view._tick_column is not None
            and index.siblingAtColumn(view._tick_column).data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
        )
        if is_ticked:
            painter.fillRect(rect, QColor(colors.soft))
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
    def _paint_text(painter, rect: QRect, index, view, colors) -> None:
        is_name = index.column() == view._name_column
        is_crossed_out = bool(index.data(IS_CROSSED_OUT_ROLE))
        font = scaled_font(1)
        font.setWeight(QFont.Weight.DemiBold if is_name else QFont.Weight.Normal)
        font.setStrikeOut(is_crossed_out and is_name)
        lines = [(str(index.data() or ''), font, colors.muted if is_crossed_out else colors.ink)]
        if view.is_name_with_details(index.column()):
            lines.append((index.data(DETAILS_ROLE), scaled_font(0.93), colors.muted))
        alignment = index.data(Qt.ItemDataRole.TextAlignmentRole) or Qt.AlignmentFlag.AlignLeft
        height = rect.height() // len(lines) if len(lines) > 1 else rect.height()
        for number, (text, line_font, color) in enumerate(lines):
            painter.setFont(line_font)
            painter.setPen(QColor(color))
            line_rect = QRect(rect.x(), rect.y() + number * height, rect.width(), height)
            if len(lines) > 1:
                line_rect.adjust(0, 5 if number == 0 else -1, 0, 2 if number == 0 else -5)
            elided = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, rect.width())
            painter.drawText(line_rect, int(Qt.AlignmentFlag(alignment) | Qt.AlignmentFlag.AlignVCenter), elided)

    @staticmethod
    def _paint_state(painter, rect: QRect, index, view, colors) -> None:
        color = getattr(colors, index.data(STATE_COLOR_ROLE))
        percent = index.data(PERCENT_ROLE)
        line = QRect(rect)
        if percent is not None:
            line.setHeight(rect.height() * 3 // 5)
        pixmap = icon_pixmap(index.data(STATE_ICON_ROLE), color, icon_size() - 1, view.devicePixelRatioF())
        painter.drawPixmap(line.x(), line.y() + (line.height() - icon_size()) // 2 + 1, pixmap)
        font = scaled_font(1)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(color))
        line.setLeft(line.x() + icon_size() + SPACE_SMALL)
        painter.drawText(line, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), index.data())
        if percent is None:
            return
        painter.setFont(scaled_font(0.93))
        percent_width = painter.fontMetrics().horizontalAdvance(_PERCENT_WIDTH_SAMPLE)
        below = QRect(rect.x(), line.bottom() - 2, rect.width(), rect.bottom() - line.bottom())
        painter.setPen(QColor(colors.ink))
        painter.drawText(below, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), f'{percent} %')
        frame = QRectF(below.x() + 0.5, below.center().y() - _BAR_HEIGHT / 2 + 0.5, 0, _BAR_HEIGHT)
        frame.setWidth(max(0, below.width() - percent_width - SPACE_SMALL))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(colors.accent))
        painter.drawRoundedRect(QRectF(frame.x(), frame.y(), frame.width() * percent / 100, frame.height()), 3, 3)
        painter.setPen(QPen(QColor(colors.control), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(frame, 3, 3)

    @staticmethod
    def _paint_action(painter, rect: QRect, index, view, colors) -> None:
        if index.column() == view._tick_column:
            pixmap = icon_pixmap('undo-2', colors.accent, _TICK_SIZE, view.devicePixelRatioF())
            painter.drawPixmap(rect.x(), rect.center().y() - _TICK_SIZE // 2, pixmap)
            return
        height = max(26, view.fontMetrics().height() + 8)
        button = QRectF(rect.x() + 0.5, rect.center().y() - height / 2 + 0.5, rect.width() - 1, height - 1)
        painter.setPen(QPen(QColor(colors.control), 1))
        painter.setBrush(QColor(colors.surface))
        painter.drawRoundedRect(button, 6, 6)
        font = scaled_font(1)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(colors.ink))
        painter.drawText(button, int(Qt.AlignmentFlag.AlignCenter), index.data())

    @staticmethod
    def _paint_tick(painter, rect: QRect, index, colors) -> None:
        box = QRectF(rect.x() + 1, rect.center().y() - _TICK_SIZE / 2 + 1, _TICK_SIZE - 2, _TICK_SIZE - 2)
        is_ticked = index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
        color = QColor(colors.accent if is_ticked else colors.control)
        painter.setPen(QPen(color, 2))
        painter.setBrush(color if is_ticked else QColor(colors.surface))
        painter.drawRoundedRect(box, 3, 3)
        if is_ticked:
            tick = icon_pixmap(f'{colors.pictures}/check', '', 14, painter.device().devicePixelRatioF())
            painter.drawPixmap(round(box.x()) + 2, round(box.y()) + 2, tick)
