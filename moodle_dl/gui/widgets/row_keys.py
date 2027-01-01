from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QWidget

from moodle_dl.gui.accessibility import show_full_text
from moodle_dl.gui.later import call_later
from moodle_dl.gui.widgets.adaptive import FlowRow

_ROWS_OF_A_PAGE = 10


def _is_hidden_with_its_row(widget: QWidget) -> bool:
    "A filter hides the parent of a row. A FlowRow only arranges the buttons inside of it."
    parent = widget.parentWidget()
    while isinstance(parent, FlowRow):
        parent = parent.parentWidget()
    return widget.isHidden() or parent.isHidden()


class RowKeys(QObject):
    """
    One stop for the Tab key in a long list of rows: the arrow keys, Page Up, Page Down, Home and End lead to the
    other rows. Without it, 200 courses are 400 stops before the next control.

    A row is a list of widgets. The first one gets the focus when the arrow keys lead to the row.
    """

    def __init__(self, parent: QObject, hint: str) -> None:
        "`hint` says that the arrow keys lead to the other rows. It appears when Tab leads into the list."
        super().__init__(parent)
        self._hint = hint
        self._rows: list[list[QWidget]] = []
        # The row that Tab leads to.
        self._stop: list[QWidget] | None = None

    def set_rows(self, rows: list[list[QWidget]], after: QWidget) -> None:
        "Rows that are created later stand at the end of the Tab order, so they are moved behind the widget `after`."
        described = {widget for row in self._rows for widget in row}
        self._rows = rows
        previous = after
        for row in rows:
            for widget in row:
                if widget not in described:
                    widget.installEventFilter(self)
                    self.describe(widget, widget.accessibleDescription())
                QWidget.setTabOrder(previous, widget)
                previous = widget
        self.shown_rows_changed()

    def describe(self, widget: QWidget, description: str) -> None:
        "For a widget of a row whose description changes later. set_rows() adds the hint to a new one."
        is_known = any(widget in row for row in self._rows)
        widget.setAccessibleDescription('. '.join(filter(None, (description, self._hint if is_known else ''))))

    def shown_rows_changed(self) -> None:
        shown = self._shown_rows()
        if shown:
            self._stop_at(self._stop if self._stop in shown else shown[0])

    def _shown_rows(self) -> list[list[QWidget]]:
        return [row for row in self._rows if not _is_hidden_with_its_row(row[0])]

    def _stop_at(self, current: list[QWidget]) -> None:
        self._stop = current
        for row in self._rows:
            for widget in row:
                widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus if row is current else Qt.FocusPolicy.ClickFocus)

    def eventFilter(self, widget, event) -> bool:
        if event.type() == QEvent.Type.FocusIn:
            row = next((row for row in self._rows if widget in row), None)
            if row is not None and row is not self._stop:
                self._stop_at(row)
            is_by_tab = event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
            if is_by_tab and len(self._shown_rows()) > 1:
                call_later(widget, lambda: self._show_hint(widget))
        elif event.type() == QEvent.Type.KeyPress:
            return self._move(widget, event.key())
        return False

    def _show_hint(self, widget: QWidget) -> None:
        if widget.hasFocus():
            texts = [text for text in (widget.toolTip(), self._hint) if text]
            show_full_text(widget, widget.rect(), '\n'.join(texts))

    def _move(self, widget: QWidget, key: int) -> bool:
        rows = self._shown_rows()
        current = next((number for number, row in enumerate(rows) if widget in row), None)
        if current is None:
            return False
        targets = {
            Qt.Key.Key_Up: max(0, current - 1),
            Qt.Key.Key_Down: min(len(rows) - 1, current + 1),
            Qt.Key.Key_PageUp: max(0, current - _ROWS_OF_A_PAGE),
            Qt.Key.Key_PageDown: min(len(rows) - 1, current + _ROWS_OF_A_PAGE),
            Qt.Key.Key_Home: 0,
            Qt.Key.Key_End: len(rows) - 1,
        }
        if key not in targets:
            return False
        column = rows[current].index(widget)
        target = rows[targets[key]]
        self._stop_at(target)
        target[min(column, len(target) - 1)].setFocus(Qt.FocusReason.OtherFocusReason)
        return True
