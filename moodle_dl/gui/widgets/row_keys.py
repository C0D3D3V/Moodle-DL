from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QWidget


class RowKeys(QObject):
    """
    One stop for the Tab key in a long list of rows: the arrow keys, Home and End lead to the other rows. Without it,
    200 courses are 400 stops before the next control.

    A row is a list of widgets. The first one gets the focus when the arrow keys lead to the row.
    """

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._rows: list[list[QWidget]] = []
        # The row that Tab leads to.
        self._stop: list[QWidget] | None = None

    def set_rows(self, rows: list[list[QWidget]], after: QWidget) -> None:
        "Rows that are created later stand at the end of the Tab order, so they are moved behind the widget `after`."
        self._rows = rows
        previous = after
        for row in rows:
            for widget in row:
                widget.installEventFilter(self)
                QWidget.setTabOrder(previous, widget)
                previous = widget
        self.shown_rows_changed()

    def shown_rows_changed(self) -> None:
        shown = self._shown_rows()
        if shown:
            self._stop_at(self._stop if self._stop in shown else shown[0])

    def _shown_rows(self) -> list[list[QWidget]]:
        # A filter hides the parent of a row.
        return [row for row in self._rows if not row[0].isHidden() and not row[0].parentWidget().isHidden()]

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
        elif event.type() == QEvent.Type.KeyPress:
            return self._move(widget, event.key())
        return False

    def _move(self, widget: QWidget, key: int) -> bool:
        rows = self._shown_rows()
        current = next((number for number, row in enumerate(rows) if widget in row), None)
        if current is None:
            return False
        targets = {
            Qt.Key.Key_Up: max(0, current - 1),
            Qt.Key.Key_Down: min(len(rows) - 1, current + 1),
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
