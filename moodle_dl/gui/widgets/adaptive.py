"""Widgets that need less width with a large font, a small window or a long translation, so that nothing is cut off."""

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QGridLayout, QLabel, QLayout, QSizePolicy, QWidget

from moodle_dl.gui.later import call_later
from moodle_dl.gui.theme import SPACE, SPACE_LARGE, SPACE_MEDIUM

_LETTERS_OF_A_COLUMN = 24


def _set_minimum_height(widget: QWidget, height: int) -> None:
    if height == widget.minimumHeight():
        return
    widget.setMinimumHeight(height)
    # A layout ignores changes that happen while it places its widgets, so it is told once more afterwards.
    call_later(widget, widget.updateGeometry)


class TextLabel(QLabel):
    "Wraps, and is always as high as its text. Qt squeezes a label that wraps when the window is low."

    def __init__(self, text: str = '') -> None:
        super().__init__(text)
        self._possible_texts: list[str] = []
        # Names and errors of Moodle must not be read as HTML.
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def hasHeightForWidth(self) -> bool:
        "Layouts inside of layouts do not use it reliably, so the label sets its height itself."
        return False

    def sizeHint(self) -> QSize:
        return QSize(super().sizeHint().width(), self.minimumHeight())

    def minimumSizeHint(self) -> QSize:
        return QSize(super().minimumSizeHint().width(), self.minimumHeight())

    def keep_room_for(self, possible_texts: list[str]) -> None:
        "The label is as high as the longest of these texts, so that nothing moves when its text changes."
        self._possible_texts = possible_texts
        self._fit_height()

    def setText(self, text: str) -> None:
        super().setText(text)
        self._fit_height()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_height()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit_height()

    def _fit_height(self) -> None:
        # Not heightForWidth(): it never returns less than the minimum height, so the label would only grow.
        margins = self.contentsMargins()
        width = self.width() - margins.left() - margins.right()
        flags = int(Qt.TextFlag.TextWordWrap) | int(self.alignment())
        metrics = self.fontMetrics()
        texts = [text for text in (self.text(), *self._possible_texts) if text]
        heights = [metrics.boundingRect(0, 0, width, 100_000, flags, text).height() for text in texts]
        _set_minimum_height(self, max(heights) + margins.top() + margins.bottom() if heights else 0)


class LabelBesideAnIcon(TextLabel):
    "As wide as its text if there is room, so that what stands behind it follows directly. Otherwise it wraps."

    def sizeHint(self) -> QSize:
        margins = self.contentsMargins()
        # The painter can need a little more width than the measured one.
        width = self.fontMetrics().horizontalAdvance(self.text()) + margins.left() + margins.right() + 2
        return QSize(width, self.minimumHeight())


class FlowRow(QWidget):
    "Widgets beside each other. Those that do not fit move to the next line."

    def __init__(self, stretched: QWidget | None = None) -> None:
        "`stretched` is the first widget and takes the width that is left in its line."
        super().__init__()
        self._flow = _FlowLayout(self, stretched)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        if stretched is not None:
            self.add(stretched)

    def add(self, widget: QWidget) -> None:
        self._flow.addWidget(widget)

    def add_at_the_right(self, widget: QWidget) -> None:
        "This widget and those after it stand at the right end."
        self._flow.pushed_right.add(widget)
        self._flow.addWidget(widget)

    def sizeHint(self) -> QSize:
        return QSize(self.width_of_one_line(), max(self.minimumHeight(), self._flow.sizeHint().height()))

    def width_of_one_line(self) -> int:
        return self._flow.sizeHint().width()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_height()

    def event(self, event) -> bool:
        # A widget appeared, disappeared or changed its text.
        if event.type() == QEvent.Type.LayoutRequest:
            self._fit_height()
        return super().event(event)

    def _fit_height(self) -> None:
        _set_minimum_height(self, self._flow.heightForWidth(self.width()))


class _FlowLayout(QLayout):
    def __init__(self, parent: QWidget, stretched: QWidget | None) -> None:
        super().__init__(parent)
        self._items = []
        self._stretched = stretched
        self.pushed_right: set[QWidget] = set()
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(SPACE_MEDIUM)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def heightForWidth(self, width: int) -> int:
        return self._place(QRect(0, 0, width, 0), is_dry_run=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._place(rect, is_dry_run=False)

    def _shown_items(self) -> list:
        return [item for item in self._items if not item.widget().isHidden()]

    def sizeHint(self) -> QSize:
        hints = [item.sizeHint() for item in self._shown_items()]
        width = sum(hint.width() for hint in hints) + self.spacing() * max(0, len(hints) - 1)
        return QSize(width, max((hint.height() for hint in hints), default=0))

    def minimumSize(self) -> QSize:
        size = QSize(0, 0)
        for item in self._shown_items():
            size = size.expandedTo(item.sizeHint())
        return size

    def _place(self, rect: QRect, is_dry_run: bool) -> int:
        "@return: The height of all lines."
        lines: list[list] = [[]]
        line_width = 0
        for item in self._shown_items():
            width = item.sizeHint().width()
            if lines[-1] and line_width + width > rect.width():
                lines.append([])
                line_width = 0
            lines[-1].append(item)
            line_width += width + self.spacing()
        y = rect.y()
        for line in lines:
            if not line:
                continue
            height = max(item.sizeHint().height() for item in line)
            widths = [min(rect.width(), item.sizeHint().width()) for item in line]
            if line[0].widget() is self._stretched:
                widths[0] = rect.width() - sum(widths[1:]) - self.spacing() * (len(line) - 1)
            if not is_dry_run:
                x = rect.x()
                free_width = rect.width() - sum(widths) - self.spacing() * (len(line) - 1)
                for item, width in zip(line, widths, strict=True):
                    if item.widget() in self.pushed_right:
                        x += free_width
                        free_width = 0
                    top = y + (height - item.sizeHint().height()) // 2
                    item.setGeometry(QRect(QPoint(x, top), QSize(width, item.sizeHint().height())))
                    x += width + self.spacing()
            y += height + self.spacing()
        return max(0, y - self.spacing() - rect.y())


class Columns(QWidget):
    "Two columns, or one if there is not enough width."

    def __init__(self, items: list[QLayout]) -> None:
        super().__init__()
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(SPACE_LARGE)
        self._grid.setVerticalSpacing(SPACE)
        self._cells = []
        for item in items:
            cell = QWidget()
            item.setContentsMargins(0, 0, 0, 0)
            cell.setLayout(item)
            self._cells.append(cell)
        self._number_of_columns = 0
        self._arrange(2)

    def _arrange(self, number_of_columns: int) -> None:
        if number_of_columns == self._number_of_columns:
            return
        self._number_of_columns = number_of_columns
        for number, cell in enumerate(self._cells):
            row, column = divmod(number, number_of_columns)
            self._grid.addWidget(cell, row, column, Qt.AlignmentFlag.AlignTop)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, number_of_columns - 1)

    def _widest_cell(self) -> int:
        return max((cell.minimumSizeHint().width() for cell in self._cells), default=0)

    def minimumSizeHint(self) -> QSize:
        "The width of one column, otherwise the page would never get narrow enough to use one."
        return QSize(self._widest_cell(), self._grid.minimumSize().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        column_width = max(self._widest_cell(), _LETTERS_OF_A_COLUMN * self.fontMetrics().averageCharWidth())
        self._arrange(2 if self.width() >= 2 * column_width + SPACE_LARGE else 1)
