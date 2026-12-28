"""The GUI without a mouse, with a screen reader, with a large font, and in German."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QAccessible  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QComboBox,
    QHeaderView,
    QLineEdit,
    QTabBar,
    QTextEdit,
    QWidget,
)

from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from moodle_dl.gui.dialogs.database_dialog import DatabaseManagementDialog  # noqa: E402
from moodle_dl.gui.dialogs.old_files_dialog import OldFilesDialog  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.widgets.adaptive import TextLabel  # noqa: E402
from moodle_dl.gui.widgets.forms import ElidedCheckBox  # noqa: E402
from tests.gui.helpers import WAIT_MS, shot  # noqa: E402

pytestmark = pytest.mark.gui

CONTROLS = (QAbstractButton, QAbstractItemView, QAbstractSpinBox, QComboBox, QLineEdit, QTabBar, QTextEdit)
MIN_TARGET_SIZE = 24


def shown_controls(top: QWidget) -> list[QWidget]:
    "Without the parts that Qt puts into a control, like the text field of a number field."
    return [
        widget
        for widget in top.findChildren(QWidget)
        if isinstance(widget, CONTROLS)
        and widget.isVisibleTo(top)
        and not isinstance(widget, QHeaderView)
        and not isinstance(widget.parentWidget(), (QAbstractSpinBox, QComboBox, QLineEdit, QTabBar, QAbstractItemView))
    ]


def description(widget: QWidget) -> str:
    text = widget.text() if isinstance(widget, QAbstractButton) else widget.accessibleName()
    return f'{type(widget).__name__} "{text}" {widget.objectName()}'


def controls_without_a_name(top: QWidget) -> list[str]:
    return [
        description(widget)
        for widget in shown_controls(top)
        if not isinstance(widget, QTabBar)
        and not QAccessible.queryAccessibleInterface(widget).text(QAccessible.Text.Name).strip()
    ]


def controls_the_keyboard_does_not_reach(top: QWidget, qtbot) -> list[str]:
    expected = {
        widget
        for widget in shown_controls(top)
        if widget.isEnabled()
        # Inside a group, the arrow keys lead to the other choices.
        and not (isinstance(widget, QAbstractButton) and widget.group() and not widget.isChecked())
    }
    next(iter(expected)).setFocus()
    reached = set()
    # More steps than controls, because Qt counts a few of its own.
    for _ in range(2 * len(expected) + 10):
        focused = top.focusWidget()
        reached.add(focused)
        qtbot.keyClick(focused, Qt.Key.Key_Tab)
    return [description(widget) for widget in expected - reached]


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


def too_small_targets(top: QWidget) -> list[str]:
    return [
        description(widget) for widget in shown_controls(top) if min(widget.width(), widget.height()) < MIN_TARGET_SIZE
    ]


def open_every_page(main_window: MainWindow, qtbot):
    "Yields the name of each page, and of each part of a page that hides the other parts."
    yield 'download'
    page = main_window.config_page
    main_window.act_config.trigger()
    qtbot.waitUntil(lambda: bool(page._course_checkboxes), timeout=WAIT_MS)
    yield 'courses'
    page.tabs.setCurrentWidget(page.options_tab)
    yield 'courses-options'
    main_window.act_settings.trigger()
    yield 'settings'
    main_window.act_notifications.trigger()
    for number in range(main_window.notifications_page.tabs.count()):
        main_window.notifications_page.tabs.setCurrentIndex(number)
        yield f'notifications-{number}'


@pytest.fixture(params=['sso', 'normal', 'token'])
def login_window(request, window):
    main_window = window()
    main_window.resize(800, 600)
    main_window.login_page.login_methods[request.param].radio.click()
    return main_window


@pytest.fixture(params=['course options', 'missing files', 'old files'])
def dialog(request, qtbot, window_with_courses):
    config, opts = window_with_courses.config, window_with_courses.opts
    if request.param == 'course options':
        opened = CourseOptionsDialog(config, opts, 303, 'Databases')
        opened.show()
        opened.load_sections_btn.click()
        qtbot.waitUntil(lambda: bool(opened._section_checkboxes), timeout=WAIT_MS)
    else:
        opened = (DatabaseManagementDialog if request.param == 'missing files' else OldFilesDialog)(config, opts)
        opened.show()
        qtbot.waitUntil(opened.refresh_btn.isEnabled, timeout=WAIT_MS)
    qtbot.addWidget(opened)
    return opened


def test_login_works_with_keyboard_and_screen_reader(login_window, qtbot):
    page = login_window.login_page

    assert controls_without_a_name(page) == []
    assert controls_the_keyboard_does_not_reach(login_window, qtbot) == []
    assert too_small_targets(page) == []


def test_every_page_works_with_keyboard_and_screen_reader(window_with_courses, qtbot):
    problems = {}
    for name in open_every_page(window_with_courses, qtbot):
        qtbot.wait(20)
        found = (
            controls_without_a_name(window_with_courses)
            + controls_the_keyboard_does_not_reach(window_with_courses, qtbot)
            + too_small_targets(window_with_courses)
        )
        if found:
            problems[name] = found

    assert problems == {}


def test_every_dialog_works_with_keyboard_and_screen_reader(dialog, qtbot):
    assert controls_without_a_name(dialog) == []
    assert controls_the_keyboard_does_not_reach(dialog, qtbot) == []
    assert too_small_targets(dialog) == []


@pytest.mark.parametrize('font', ['normal font', 'large font'])
def test_german_texts_are_not_cut_off_at_800_x_600(request, german, font, qtbot):
    if font == 'large font':
        request.getfixturevalue('large_font')
    main_window = request.getfixturevalue('window_with_courses')
    problems = {}
    for name in open_every_page(main_window, qtbot):
        qtbot.wait(50)
        shot(main_window, f'{name}-german-{font.replace(" ", "-")}')
        found = cut_off_texts(main_window)
        if found:
            problems[name] = found

    assert main_window.act_config.text() == 'Kurse'
    assert problems == {}


def test_the_focus_never_leaves_the_visible_part_of_a_page(window_with_courses, qtbot):
    window_with_courses.act_settings.trigger()
    page = window_with_courses.settings_page
    page.save_btn.setFocus()

    qtbot.keyClick(page.save_btn, Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)

    assert page.cb_verbose.hasFocus() or window_with_courses.focusWidget() is page.cb_verbose
    qtbot.waitUntil(lambda: not page.cb_verbose.visibleRegion().isEmpty(), timeout=WAIT_MS)
