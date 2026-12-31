"""Questions and messages in a window of their own: on a low screen the text scrolls, and the buttons stay in sight."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QPushButton, QWidget  # noqa: E402

from moodle_dl.gui.dialogs import confirm as confirm_module  # noqa: E402
from moodle_dl.gui.dialogs.confirm import confirm, tell  # noqa: E402
from tests.gui.helpers import let_qt_finish, shot  # noqa: E402
from tests.gui.layout_checks import cut_off_texts  # noqa: E402

pytestmark = pytest.mark.gui

HEIGHT_OF_THE_SCREEN = 600
LONG_TEXT = 'Others in the same network can read the key to your account and act in your name. ' * 12


@pytest.fixture
def parent(qtbot, theme):
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.resize(800, HEIGHT_OF_THE_SCREEN)
    widget.show()
    return widget


@pytest.fixture
def look(monkeypatch):
    "@return: A function that sets what looks at the open dialog, on a screen with 800 x 600"
    monkeypatch.setattr(confirm_module, '_usable_height', lambda _: HEIGHT_OF_THE_SCREEN)

    def set_look(function):
        def exec_dialog(dialog):
            dialog.show()
            let_qt_finish()
            function(dialog)
            return dialog.result()

        monkeypatch.setattr(confirm_module._MessageDialog, 'exec', exec_dialog)

    return set_look


def assert_buttons_in_sight(dialog):
    assert dialog.height() <= HEIGHT_OF_THE_SCREEN
    for button in dialog.findChildren(QPushButton):
        assert button.visibleRegion().boundingRect() == button.rect()
        assert dialog.rect().contains(button.mapTo(dialog, QPoint(0, button.height() - 1)))
    assert cut_off_texts(dialog) == []


@pytest.mark.parametrize('answer', [Qt.Key.Key_Return, Qt.Key.Key_Escape], ids=['Enter', 'Escape'])
def test_a_long_question_scrolls_and_its_safe_answer_stays_the_default(large_font, parent, look, qtbot, answer):
    def look_at(dialog):
        shot(dialog, 'question-too-long')
        assert_buttons_in_sight(dialog)
        focused, scroll_bar = dialog.focusWidget(), dialog.scroll.verticalScrollBar()
        assert focused.objectName() == 'keep'
        assert focused.isDefault()
        assert dialog.accessibleDescription() == LONG_TEXT
        assert scroll_bar.value() == 0
        qtbot.keyClick(focused, Qt.Key.Key_PageDown)
        after_one_page = scroll_bar.value()
        qtbot.keyClick(focused, Qt.Key.Key_End)
        assert 0 < after_one_page <= scroll_bar.value() == scroll_bar.maximum()
        assert dialog.focusWidget() is focused
        qtbot.keyClick(focused, Qt.Key.Key_Home)
        assert scroll_bar.value() == 0
        qtbot.keyClick(focused, answer)

    look(look_at)

    assert not confirm(parent, 'Send the key?', LONG_TEXT, 'Allow', 'Do not allow', is_dangerous=True)


def test_page_down_in_a_question_keeps_two_lines_in_sight_as_on_every_page(large_font, parent, look, qtbot):
    def look_at(dialog):
        scroll_bar, height = dialog.scroll.verticalScrollBar(), dialog.scroll.viewport().height()
        assert scroll_bar.maximum() > 2 * height
        one_page = height - 2 * dialog.scroll.fontMetrics().lineSpacing()

        qtbot.keyClick(dialog.focusWidget(), Qt.Key.Key_PageDown)
        assert scroll_bar.value() == one_page
        qtbot.keyClick(dialog.focusWidget(), Qt.Key.Key_PageDown)
        assert scroll_bar.value() == 2 * one_page
        qtbot.keyClick(dialog.focusWidget(), Qt.Key.Key_PageUp)
        assert scroll_bar.value() == one_page
        qtbot.keyClick(dialog.focusWidget(), Qt.Key.Key_Escape)

    look(look_at)

    assert not confirm(parent, 'Send the key?', LONG_TEXT * 4, 'Allow', 'Do not allow')


def test_a_message_with_details_keeps_its_button_in_sight(large_font, parent, look, qtbot):
    def look_at(dialog):
        assert_buttons_in_sight(dialog)
        qtbot.keyClick(dialog.focusWidget(), Qt.Key.Key_Tab)
        let_qt_finish()
        assert dialog.focusWidget() is dialog.details
        assert dialog.details.visibleRegion().boundingRect().height() == dialog.details.height()

    look(look_at)

    tell(parent, 'Failed files', LONG_TEXT, '\n'.join(f'file {number}' for number in range(40)))


@pytest.mark.parametrize('text', ['Really?', LONG_TEXT[:400]], ids=['short', 'some lines'])
def test_a_question_that_fits_does_not_scroll(parent, look, text):
    def look_at(dialog):
        page = dialog.scroll.widget()
        assert page.height() == dialog.scroll.viewport().height()
        assert not dialog.scroll.verticalScrollBar().isVisible()
        assert_buttons_in_sight(dialog)
        # No empty room between the text and the buttons
        assert page.height() <= max(page.minimumSizeHint().height(), page.sizeHint().height()) + 1

    look(look_at)

    confirm(parent, 'Delete?', text, 'Delete', 'Keep')
