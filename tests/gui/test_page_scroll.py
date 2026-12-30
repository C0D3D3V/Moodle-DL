"""A page keeps a message in sight while its layout still changes, until the user takes over."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from moodle_dl.gui.widgets.page_scroll import PageScroll  # noqa: E402
from tests.gui.helpers import let_qt_finish  # noqa: E402
from tests.gui.layout_checks import is_in_sight  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def page(qtbot):
    page = PageScroll()
    page.pressed, page.above, page.message, page.below = QPushButton('Go'), QLabel(), QLabel('Done'), QLabel()
    page.below.setFixedHeight(3000)
    for widget in (page.pressed, page.above, page.message, page.below):
        page.content.addWidget(widget)
    qtbot.addWidget(page)
    page.resize(300, 200)
    page.show()
    page.pressed.setFocus()
    page.follow_message(page.message)
    let_qt_finish()
    return page


def change_the_layout(page, height: int = 1000) -> None:
    page.above.setFixedHeight(height)
    let_qt_finish()


def test_a_message_stays_in_sight_however_late_the_layout_changes(page, qtbot):
    qtbot.wait(1200)  # fixed wait: no limit in time may end it

    change_the_layout(page)

    assert page.verticalScrollBar().value() > 0
    assert is_in_sight(page.message)


def test_the_page_stays_where_the_user_scrolls(page):
    middle = QPointF(page.viewport().rect().center())
    wheel = QWheelEvent(
        middle,
        page.viewport().mapToGlobal(middle),
        QPoint(),
        QPoint(0, -1200),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(page.viewport(), wheel)
    place = page.verticalScrollBar().value()

    change_the_layout(page)

    assert place > 0
    assert page.verticalScrollBar().value() == place


def test_the_page_does_not_follow_after_the_focus_has_moved(page):
    page.pressed.clearFocus()

    change_the_layout(page)

    assert page.verticalScrollBar().value() == 0


def test_the_page_does_not_scroll_to_a_message_that_was_closed(page):
    page.message.hide()
    page.pressed.hide()

    change_the_layout(page)

    assert page.verticalScrollBar().value() == 0
