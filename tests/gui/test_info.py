"""The icon that opens a longer explanation in the page."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QAccessible  # noqa: E402
from PySide6.QtWidgets import QCheckBox, QDialog, QLineEdit, QVBoxLayout  # noqa: E402

from moodle_dl.gui.widgets.forms import LabelWithInfo, field, option  # noqa: E402
from moodle_dl.gui.widgets.info import InfoButton, close_explanations  # noqa: E402
from tests.gui.helpers import WAIT_MS, shot  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def dialog(qtbot):
    "A dialog with an option, a field and a heading that each have an info icon."
    opened = QDialog()
    layout = QVBoxLayout(opened)
    opened.tick = QCheckBox('Name every file', objectName='complete_lists')
    opened.line = QLineEdit()
    layout.addLayout(option(opened.tick, 'A mail can get long.', 'Without the tick, a long list ends early.'))
    layout.addLayout(field('step', 'Size of a step', opened.line, more='Leave this as it is.'))
    layout.addLayout(LabelWithInfo('Videos', 'heading', 'videos', 'Moodle offers them only through a page.'))
    qtbot.addWidget(opened)
    opened.resize(600, 400)
    opened.show()
    with qtbot.waitActive(opened, timeout=WAIT_MS):
        opened.activateWindow()
    opened.info = opened.findChild(InfoButton, 'info_complete_lists')
    return opened


def spoken(button: InfoButton, what: QAccessible.Text) -> str:
    return QAccessible.queryAccessibleInterface(button).text(what)


@pytest.mark.parametrize(
    'key', [Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter], ids=['space', 'return', 'enter']
)
def test_keyboard_opens_and_closes_the_explanation(dialog, qtbot, key):
    dialog.info.setFocus()

    qtbot.keyClick(dialog.info, key)
    text_while_open = spoken(dialog.info, QAccessible.Text.Description)
    was_open = dialog.info.is_open()
    shot(dialog, 'info-open')
    qtbot.keyClick(dialog.info, key)

    assert was_open
    assert text_while_open == 'Without the tick, a long list ends early.'
    assert not dialog.info.is_open()
    assert spoken(dialog.info, QAccessible.Text.Description) != text_while_open
    assert not dialog.tick.isChecked()


def test_escape_closes_the_explanation_and_only_then_the_dialog(dialog, qtbot):
    dialog.info.setFocus()
    dialog.info.click()

    qtbot.keyClick(dialog.info, Qt.Key.Key_Escape)
    after_the_first = dialog.info.is_open(), dialog.isVisible()
    qtbot.keyClick(dialog.info, Qt.Key.Key_Escape)

    assert after_the_first == (False, True)
    assert not dialog.isVisible()


def test_tab_leads_from_the_option_to_its_icon_and_on(dialog, qtbot):
    dialog.tick.setFocus()
    order = []
    for _ in range(3):
        qtbot.keyClick(dialog.focusWidget(), Qt.Key.Key_Tab)
        order.append(dialog.focusWidget().objectName())

    assert order == ['info_complete_lists', 'info_step', 'step']


def test_a_screen_reader_hears_what_each_icon_explains(dialog, monkeypatch):
    said = []
    monkeypatch.setattr('moodle_dl.gui.widgets.info.announce', lambda _widget, text: said.append(text))
    buttons = dialog.findChildren(InfoButton)

    dialog.info.click()
    dialog.info.click()

    names = {spoken(button, QAccessible.Text.Name) for button in buttons}
    assert names == {'Info: Name every file', 'Info: Size of a step', 'Info: Videos'}
    assert {QAccessible.queryAccessibleInterface(button).role() for button in buttons} == {QAccessible.Role.Button}
    assert not any(QAccessible.queryAccessibleInterface(button).state().checkable for button in buttons)
    assert min(min(button.width(), button.height()) for button in buttons) >= 24
    assert said == ['Without the tick, a long list ends early.', 'Closed']


def test_the_icon_works_while_its_option_can_not_be_chosen(dialog, qtbot):
    dialog.tick.setEnabled(False)

    qtbot.mouseClick(dialog.info, Qt.MouseButton.LeftButton)

    assert dialog.info.is_open()


def test_an_opened_page_shows_only_the_short_sentences(dialog):
    dialog.info.click()

    close_explanations(dialog)

    assert not dialog.info.is_open()
