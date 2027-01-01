"""What must hold for every page and dialog, whatever it shows. Import it only with PySide6."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QAbstractButton, QTextEdit, QWidget

from moodle_dl.gui.widgets.adaptive import TextLabel
from moodle_dl.gui.widgets.forms import ElidedCheckBox
from moodle_dl.gui.widgets.page_scroll import PageScroll, page_scroll_around
from tests.gui.helpers import let_qt_finish


def description(widget: QWidget) -> str:
    text = widget.text() if isinstance(widget, QAbstractButton) else widget.accessibleName()
    return f'{type(widget).__name__} "{text}" {widget.objectName()}'


def cut_off_texts(top: QWidget) -> list[str]:
    cut_off = []
    for widget in top.findChildren(QWidget):
        if not widget.isVisibleTo(top):
            continue
        if isinstance(widget, TextLabel) and widget.text():
            is_cut = widget.height() < widget.minimumHeight()
        elif isinstance(widget, QAbstractButton) and widget.text() and not isinstance(widget, ElidedCheckBox):
            needed = widget.minimumSizeHint()
            is_cut = widget.width() < needed.width() or widget.height() < needed.height()
        elif isinstance(widget, QTextEdit):
            is_cut = widget.viewport().height() < 3 * widget.fontMetrics().lineSpacing()
        else:
            continue
        if is_cut:
            cut_off.append(description(widget) if isinstance(widget, QAbstractButton) else widget.text())
    return cut_off


def pages_that_scroll_sideways(top: QWidget) -> list[str]:
    return [
        f'{scroll.objectName()} scrolls sideways'
        for scroll in top.findChildren(PageScroll)
        if scroll.isVisibleTo(top) and scroll.horizontalScrollBar().maximum() > 0
    ]


def is_in_sight(message: QWidget, below: QWidget | None = None) -> bool:
    """
    Whole, or from its first line on if it is higher than its page.
    @param below: The control with the focus. It stays in sight too, so there is less room for the message.
    """
    seen = message.visibleRegion().boundingRect()
    room = page_scroll_around(message).viewport().height()
    if below is not None:
        if below.visibleRegion().boundingRect() != below.rect():
            return False
        room -= message.mapToGlobal(QPoint(0, 0)).y() - below.mapToGlobal(QPoint(0, 0)).y()
    return seen.width() == message.width() and seen.top() == 0 and seen.height() == min(message.height(), room)


def can_be_read_with_the_keyboard(text: TextLabel, qtbot) -> bool:
    "With Page Down, from the first line to the last. No line may be cut in two, so the parts have to overlap."
    line = text.fontMetrics().lineSpacing()
    seen_until = 0
    while True:
        seen = text.visibleRegion().boundingRect()
        is_next_part = seen.top() <= max(0, seen_until - line) and seen.bottom() >= seen_until
        if seen.width() != text.width() or not is_next_part:
            return False
        seen_until = seen.bottom() + 1
        if seen_until == text.height():
            return True
        qtbot.keyClick(text.window().focusWidget(), Qt.Key.Key_PageDown)
        let_qt_finish()
