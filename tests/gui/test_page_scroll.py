"""A page keeps a message in sight while its layout still changes, until the user takes over."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from moodle_dl.gui.widgets.adaptive import TextLabel  # noqa: E402
from moodle_dl.gui.widgets.info import Explanation, InfoButton  # noqa: E402
from moodle_dl.gui.widgets.page_scroll import PageScroll  # noqa: E402
from tests.gui.helpers import let_qt_finish  # noqa: E402
from tests.gui.layout_checks import can_be_read_with_the_keyboard, is_in_sight  # noqa: E402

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


def test_a_message_stays_in_sight_when_the_layout_changes(page):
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


def test_no_line_of_a_long_text_is_skipped_or_cut_with_page_down(page, qtbot):
    text = TextLabel('A long explanation. ' * 200)
    page.content.insertWidget(1, text)
    page.show_top()
    let_qt_finish()
    page.verticalScrollBar().setValue(text.y())

    assert text.height() > 3 * page.viewport().height()
    assert can_be_read_with_the_keyboard(text, qtbot)
    place = page.verticalScrollBar().value()
    qtbot.keyClick(page.pressed, Qt.Key.Key_PageUp)
    assert page.verticalScrollBar().value() < place


@pytest.fixture
def page_in_a_page(qtbot):
    "The lower part of the inner page is below the edge of the outer one, as on the page Courses with a large font."
    outer, inner = PageScroll(), PageScroll()
    heading = QLabel('Courses')
    heading.setFixedHeight(200)
    inner.setFixedHeight(350)
    outer.content.addWidget(heading)
    outer.content.addWidget(inner)
    outer.explanation = Explanation('A long explanation. ' * 100)
    outer.info = InfoButton('Quizzes', 'quizzes', outer.explanation)
    inner.content.addWidget(outer.info)
    inner.content.addWidget(outer.explanation)
    inner.content.addStretch()
    qtbot.addWidget(outer)
    outer.resize(400, 400)
    outer.show()
    outer.info.setFocus()
    let_qt_finish()
    return outer


def test_an_explanation_comes_into_sight_in_a_page_inside_of_another_one(page_in_a_page, qtbot):
    page_in_a_page.info.click()
    let_qt_finish()

    assert is_in_sight(page_in_a_page.explanation.label, below=page_in_a_page.info)
    assert can_be_read_with_the_keyboard(page_in_a_page.explanation.label, qtbot)


def test_the_outer_page_scrolls_when_the_inner_one_is_at_its_end(page_in_a_page, qtbot):
    page_in_a_page.info.click()
    let_qt_finish()
    page_in_a_page.show_top()
    for _ in range(100):
        qtbot.keyClick(page_in_a_page.info, Qt.Key.Key_PageDown)

    bar = page_in_a_page.verticalScrollBar()
    assert bar.value() == bar.maximum() > 0
