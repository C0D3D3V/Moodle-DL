import shiboken6
from PySide6.QtCore import QElapsedTimer, QEvent, Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QVBoxLayout, QWidget

from moodle_dl.gui.later import call_later
from moodle_dl.gui.theme import SPACE, SPACE_SMALL, set_kind

_FOLLOW_MILLISECONDS = 1000
_SEEN_AROUND_THE_FOCUS = 64


class PageScroll(QScrollArea):
    """
    Scrolls a page from top to bottom. `content` is the layout of a new page, unless `page` is given.

    A field that just got the focus stays in sight while the page around it still changes, for example because a
    message appears.
    """

    def __init__(
        self, page: QWidget | None = None, margins: tuple[int, int, int, int] = (0, 0, SPACE_SMALL, 0)
    ) -> None:
        super().__init__()
        self._followed: QWidget | None = None
        self._followed_until: QWidget | None = None
        self._followed_since = QElapsedTimer()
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

    def follow(self, focused: QWidget, until: QWidget | None = None) -> None:
        "`until` is a widget below that should be in sight too, for example a message."
        if focused is not self._followed or until is not None:
            self._followed_until = until
        self._followed = focused
        self._followed_since.start()
        self._show_followed()

    def show_top(self) -> None:
        self._followed = None
        self.verticalScrollBar().setValue(0)

    def _show_followed(self) -> None:
        if self._followed is None or not shiboken6.isValid(self._followed):
            return
        if self._followed_since.elapsed() < _FOLLOW_MILLISECONDS and self._followed is self.window().focusWidget():
            until = self._followed_until
            if until is not None and shiboken6.isValid(until):
                self.ensureWidgetVisible(until, 0, 0)
                self.ensureWidgetVisible(self._followed, 0, 0)
            else:
                # The control after it is in sight too, for example the button below the last field.
                self.ensureWidgetVisible(self._followed, 0, _SEEN_AROUND_THE_FOCUS)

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
