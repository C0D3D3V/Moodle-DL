import shiboken6
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtWidgets import QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from moodle_dl.gui.later import call_later
from moodle_dl.gui.theme import SPACE, SPACE_SMALL, set_kind

_SEEN_AROUND_THE_FOCUS = 64


class PageScroll(QScrollArea):
    """
    Scrolls a page from top to bottom. `content` is the layout of a new page, unless `page` is given.

    A field that just got the focus stays in sight while the page around it still changes, for example because a
    message appears. This ends when the user scrolls or the focus moves on.
    """

    def __init__(
        self, page: QWidget | None = None, margins: tuple[int, int, int, int] = (0, 0, SPACE_SMALL, 0)
    ) -> None:
        super().__init__()
        # The last one wins if there is no room for all of them.
        self._followed: list[QWidget] = []
        self._followed_with_focus_on: QWidget | None = None
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if page is None:
            page = QWidget()
            self.content = QVBoxLayout(page)
            self.content.setContentsMargins(*margins)
            self.content.setSpacing(SPACE)
            self.setMinimumHeight(6 * self.fontMetrics().lineSpacing())
        set_kind(page, 'page')
        self.setWidget(page)
        page.installEventFilter(self)
        # Only for the mouse and the keyboard, not for setValue().
        self.verticalScrollBar().actionTriggered.connect(self._stop_to_follow)

    def follow(self, focused: QWidget, until: QWidget | None = None) -> None:
        "`until` is a widget below that should be in sight too, for example a message."
        is_same = bool(self._followed) and focused is self._followed_with_focus_on
        if until is not None:
            # The name of a field stands directly above it.
            names = [label for label in self.widget().findChildren(QLabel) if label.buddy() is focused]
            is_on_the_page = self.widget().isAncestorOf(focused)
            self._followed = [until, focused, *names] if is_on_the_page else [until]
        elif not is_same:
            self._followed = [focused]
        self._start_to_follow(focused)

    def follow_message(self, message: QWidget) -> None:
        "The result of an action is more important than the button that was pressed."
        focused = self.window().focusWidget()
        is_on_the_page = focused is not None and self.widget().isAncestorOf(focused)
        self._followed = [focused, message] if is_on_the_page else [message]
        self._start_to_follow(focused)

    def _start_to_follow(self, focused: QWidget | None) -> None:
        self._followed_with_focus_on = focused
        self._show_followed()

    def _stop_to_follow(self) -> None:
        self._followed = []

    def show_top(self) -> None:
        self._stop_to_follow()
        self.verticalScrollBar().setValue(0)

    def _show_followed(self) -> None:
        if self._followed_with_focus_on is not self.window().focusWidget():
            self._stop_to_follow()
        # A message can be closed in the meantime.
        self._followed = [widget for widget in self._followed if shiboken6.isValid(widget) and not widget.isHidden()]
        if not self._followed:
            return
        if self._followed == [self._followed_with_focus_on]:
            # The control after it is in sight too, for example the button below the last field.
            self.ensureWidgetVisible(self._followed[0], 0, _SEEN_AROUND_THE_FOCUS)
            return
        for widget in self._followed:
            self._show(widget)
        # What they show can have grown or moved in this page only.
        if around := page_scroll_around(self):
            around._show_followed()

    def _show(self, widget: QWidget) -> None:
        "Unlike ensureWidgetVisible(), which shows only the cursor of a text field, and the middle of a high widget."
        scroll_bar, height = self.verticalScrollBar(), self.viewport().height()
        top = widget.mapTo(self.widget(), QPoint(0, 0)).y()
        at_the_lower_edge = top + widget.height() - height
        scroll_bar.setValue(min(top, max(scroll_bar.value(), at_the_lower_edge)))

    def keyPressEvent(self, event) -> None:
        directions = {Qt.Key.Key_PageDown: 1, Qt.Key.Key_PageUp: -1}
        if event.key() not in directions or event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            super().keyPressEvent(event)
            return
        # Around this page, another one can hide a part of it.
        height_in_sight = self.viewport().visibleRegion().boundingRect().height()
        # A line that is cut off at the edge is whole on the next page.
        line = self.fontMetrics().lineSpacing()
        scroll_bar = self.verticalScrollBar()
        before = scroll_bar.value()
        self._stop_to_follow()
        scroll_bar.setValue(before + directions[event.key()] * max(line, height_in_sight - 2 * line))
        # At its end, the page around this one scrolls.
        event.setAccepted(scroll_bar.value() != before)

    def eventFilter(self, page, event) -> bool:
        if page is self.widget() and event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            call_later(self, self._show_followed)
        return False

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        call_later(self, self._show_followed)


def page_scroll_around(widget: QWidget) -> PageScroll | None:
    ancestor = widget.parentWidget()
    while ancestor is not None and not isinstance(ancestor, PageScroll):
        ancestor = ancestor.parentWidget()
    return ancestor


def bring_into_sight(message: QWidget, focused: QWidget | None = None) -> None:
    """
    Also if a page that scrolls stands inside of another one.
    @param focused: The control with the focus. It wins if there is no room for both
    """
    scroll = page_scroll_around(message)
    while scroll is not None:
        if focused is None:
            scroll.follow_message(message)
        else:
            scroll.follow(focused, until=message)
        scroll = page_scroll_around(scroll)
