"""A page keeps a message in sight while its layout still changes, until the user takes over."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget  # noqa: E402

from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from moodle_dl.gui.widgets.adaptive import TextLabel  # noqa: E402
from moodle_dl.gui.widgets.forms import let_the_page_scroll_over  # noqa: E402
from moodle_dl.gui.widgets.info import Explanation, InfoButton  # noqa: E402
from moodle_dl.gui.widgets.page_scroll import PageScroll, bring_into_sight  # noqa: E402
from tests.gui.helpers import let_qt_finish, open_every_page  # noqa: E402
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


def test_a_control_outside_of_the_page_is_not_followed(qtbot, qtlog):
    window, page, outside, message = QWidget(), PageScroll(), QPushButton('Close'), QLabel('Done')
    page.content.addSpacing(1000)
    page.content.addWidget(message)
    layout = QVBoxLayout(window)
    layout.addWidget(page)
    layout.addWidget(outside)
    qtbot.addWidget(window)
    window.resize(300, 200)
    window.show()
    outside.setFocus()

    bring_into_sight(message, outside)
    let_qt_finish()

    assert is_in_sight(message)
    assert [record.message for record in qtlog.records if 'mapTo' in record.message] == []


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


@pytest.fixture(params=['number', 'choice'])
def field_with_value(page, request):
    "@return: The field with the focus, and a function that reads its value"
    if request.param == 'number':
        control = QSpinBox()
        control.setRange(1, 65535)
        control.setValue(587)
        read = control.value
    else:
        control = QComboBox()
        control.addItems(list('abcdefghijklmnopqrstuvwxyz'))
        control.setCurrentIndex(12)
        read = control.currentIndex
    page.content.insertWidget(1, control)
    let_the_page_scroll_over([control])
    page.show_top()
    control.setFocus()
    let_qt_finish()
    return control, read


def test_page_down_in_a_field_scrolls_the_page_once_and_keeps_the_value(page, field_with_value, qtbot):
    control, read = field_with_value
    before = read()
    bar = page.verticalScrollBar()

    qtbot.keyClick(page.pressed, Qt.Key.Key_PageDown)
    from_a_button = bar.value()
    page.show_top()
    qtbot.keyClick(control, Qt.Key.Key_PageDown)

    assert bar.value() == from_a_button > 0
    qtbot.keyClick(control, Qt.Key.Key_PageUp)
    assert bar.value() == 0
    assert read() == before


def test_the_arrow_keys_still_change_the_value(field_with_value, qtbot):
    control, read = field_with_value
    before = read()

    qtbot.keyClick(control, Qt.Key.Key_Down)
    assert read() != before
    qtbot.keyClick(control, Qt.Key.Key_Up)
    assert read() == before


@pytest.mark.parametrize('has_focus', [True, False])
def test_the_wheel_is_passed_on_to_the_page_and_keeps_the_value(field_with_value, has_focus):
    control, read = field_with_value
    before = read()
    if not has_focus:
        control.clearFocus()

    assert turn_the_wheel(control)

    assert control.hasFocus() == has_focus
    assert read() == before


def test_the_open_list_of_a_choice_still_scrolls_with_the_wheel(page):
    control = QComboBox()
    control.addItems([f'Entry {number}' for number in range(100)])
    page.content.insertWidget(1, control)
    let_the_page_scroll_over([control])
    control.showPopup()
    let_qt_finish()

    turn_the_wheel(control.view().viewport())

    assert control.view().verticalScrollBar().value() > 0
    control.hidePopup()


@pytest.mark.parametrize('key', [Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_2, Qt.Key.Key_B])
def test_the_first_key_only_brings_a_field_back_into_sight(field_with_value, qtbot, key):
    control, read = field_with_value
    is_typed_into_the_other_kind = key == (Qt.Key.Key_B if isinstance(control, QSpinBox) else Qt.Key.Key_2)
    before = read()
    for _ in range(3):
        qtbot.keyClick(control, Qt.Key.Key_PageDown)
    assert not is_in_sight(control)

    qtbot.keyClick(control, key)
    assert is_in_sight(control)
    assert read() == before

    qtbot.keyClick(control, key)
    assert (read() != before) != is_typed_into_the_other_kind


def test_tab_leaves_a_field_that_is_out_of_sight(page, field_with_value, qtbot):
    control, _read = field_with_value
    page.content.insertWidget(2, QPushButton('Next'))
    qtbot.keyClick(control, Qt.Key.Key_PageDown)

    qtbot.keyClick(control, Qt.Key.Key_Tab)

    assert not control.hasFocus()


def number_and_choice_fields(window: QWidget) -> list[QSpinBox | QComboBox]:
    return window.findChildren(QSpinBox) + window.findChildren(QComboBox)


def turn_the_wheel(control: QWidget) -> bool:
    "@return: Whether Qt would pass a real event on to the page. It does not do that with an event of a test."
    middle = QPointF(control.rect().center())
    no_button, no_modifier = Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier
    phase = Qt.ScrollPhase.NoScrollPhase
    wheel = QWheelEvent(
        middle, control.mapToGlobal(middle), QPoint(), QPoint(0, -120), no_button, no_modifier, phase, False
    )
    QApplication.sendEvent(control, wheel)
    return not wheel.isAccepted()


def test_no_field_of_the_program_changes_its_value_while_the_page_scrolls(window_with_courses, qtbot):
    "With the wheel, also while the field has the focus, and with Page Up and Page Down"
    dialog = CourseOptionsDialog(window_with_courses.config, window_with_courses.opts, 101, 'Algebra')
    qtbot.addWidget(dialog)
    checked = set()
    fields = number_and_choice_fields(dialog)
    for _name in open_every_page(window_with_courses, qtbot):
        fields += number_and_choice_fields(window_with_courses)
        while fields:
            control = fields.pop()
            is_number = isinstance(control, QSpinBox)
            read, write = (
                (control.value, control.setValue) if is_number else (control.currentIndex, control.setCurrentIndex)
            )
            saved = read()
            # Otherwise a changed channel asks what to do with the changes.
            control.blockSignals(True)
            for start, key in ((1, Qt.Key.Key_PageDown), (2, Qt.Key.Key_PageUp)):
                write(start)
                before = read()
                QApplication.sendEvent(control, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))
                assert read() == before, control.objectName()
            write(1)
            before = read()
            for change_the_focus in (control.setFocus, control.clearFocus):
                change_the_focus()
                turn_the_wheel(control)
                assert read() == before, control.objectName()
            write(saved)
            control.blockSignals(False)
            # With another policy, the wheel gives the field the focus and then changes it.
            assert control.focusPolicy() == Qt.FocusPolicy.StrongFocus, control.objectName()
            checked.add(control.objectName())

    assert {'mail_server_port', 'language', 'channel', 'download_open_quiz_attempts'} <= checked
