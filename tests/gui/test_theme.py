"""Colours, icons and the style sheet: one place, enough contrast, and the look follows the system."""

import re
from collections import Counter

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QPoint, QRect, QSize, Qt  # noqa: E402
from PySide6.QtGui import QAction, QColor, QImage, QPalette  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStyle,
    QStyleOptionButton,
    QTabBar,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.gui.dialogs.old_files_dialog import OldFilesDialog  # noqa: E402
from moodle_dl.gui.icon_loader import set_icon  # noqa: E402
from moodle_dl.gui.theme import (  # noqa: E402
    CONTROL_PAIRS,
    DARK,
    ICON_FOLDER,
    LEVELS,
    LIGHT,
    TEXT_PAIRS,
    Colors,
    build_style_sheet,
    high_contrast_colors,
)
from moodle_dl.gui.widgets.channel_list import ChannelEntry, ChannelList  # noqa: E402
from moodle_dl.gui.widgets.file_table import FileRow, FileTable, FileTableModel, _Room  # noqa: E402
from moodle_dl.gui.widgets.forms import button, lines_field  # noqa: E402
from moodle_dl.gui.widgets.message import Message  # noqa: E402
from moodle_dl.gui.widgets.side_navigation import SideNavigation  # noqa: E402
from moodle_dl.notifications import ChannelState  # noqa: E402
from moodle_dl.types import Course, File  # noqa: E402
from tests.contrast import contrast  # noqa: E402
from tests.gui.helpers import WAIT_MS, open_every_page, shot  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.mark.parametrize('colors', [LIGHT, DARK], ids=['light', 'dark'])
@pytest.mark.parametrize(('pairs', 'needed'), [(TEXT_PAIRS, 4.5), (CONTROL_PAIRS, 3)], ids=['text', 'controls'])
def test_colors_have_enough_contrast(colors: Colors, pairs, needed):
    too_low = {
        pair: round(contrast(getattr(colors, pair[0]), getattr(colors, pair[1])), 2)
        for pair in pairs
        if contrast(getattr(colors, pair[0]), getattr(colors, pair[1])) < needed
    }

    assert too_low == {}


@pytest.mark.parametrize('colors', [LIGHT, DARK], ids=['light', 'dark'])
def test_pictures_of_the_style_sheet_have_the_colors_of_the_theme(colors: Colors):
    drawn = {
        path.stem: re.search(r'stroke="(#\w+)"', path.read_text(encoding='utf-8'))[1]
        for path in (ICON_FOLDER / colors.pictures).glob('*.svg')
    }

    assert {drawn.pop('check'), drawn.pop('minus')} == {colors.on_accent}
    assert set(drawn.values()) == {colors.ink}


def test_the_style_sheet_names_no_color_and_finds_its_pictures(qapp):
    sheet = build_style_sheet(LIGHT, qapp.font())
    pictures = re.findall(r'url\(\w+:([\w/-]+\.svg)\)', sheet)

    assert '$' not in sheet
    assert set(re.findall(r'#[0-9A-Fa-f]{6}', sheet)) <= set(vars(LIGHT).values())
    assert pictures
    assert all((ICON_FOLDER / picture).is_file() for picture in pictures)


def test_no_page_has_a_color_of_its_own():
    gui_folder = ICON_FOLDER.parent
    with_colors = [
        path.name
        for path in gui_folder.rglob('*.py')
        if path.name != 'theme.py'
        and re.search(r'#[0-9A-Fa-f]{3,6}\b|setStyleSheet|QColor\(\d', path.read_text('utf-8'))
    ]

    assert with_colors == []


def test_icons_and_palette_follow_the_theme(qapp, qtbot, theme):
    button = QPushButton()
    qtbot.addWidget(button)
    set_icon(button, 'download')
    in_the_light = button.icon().pixmap(18).toImage()

    theme.use(DARK)

    assert button.icon().pixmap(18).toImage() != in_the_light
    assert qapp.palette().color(QPalette.ColorRole.WindowText) == QColor(DARK.ink)


def test_high_contrast_uses_only_the_colors_of_the_system():
    system = QPalette()
    system.setColor(QPalette.ColorRole.Window, QColor('#000000'))
    system.setColor(QPalette.ColorRole.WindowText, QColor('#ffff00'))
    system.setColor(QPalette.ColorRole.Highlight, QColor('#00ffff'))
    system.setColor(QPalette.ColorRole.HighlightedText, QColor('#000000'))

    colors = high_contrast_colors(system)

    assert set(vars(colors).values()) == {'#000000', '#ffff00', '#00ffff', 'dark'}
    assert all(contrast(getattr(colors, text), getattr(colors, ground)) >= 4.5 for text, ground in TEXT_PAIRS)


def test_texts_grow_with_the_font_of_the_system(qapp, qtbot, window, large_font):
    font = qapp.font()
    main_window = window()
    title = next(label for label in main_window.findChildren(QLabel) if label.property('kind') == 'title')
    size_before = title.font().pointSizeF()

    font.setPointSizeF(font.pointSizeF() * 1.5)
    qapp.setFont(font)

    qtbot.waitUntil(lambda: title.font().pointSizeF() > 1.4 * size_before)


def black_and_white_system() -> QPalette:
    system = QPalette()
    system.setColor(QPalette.ColorRole.Window, QColor('#000000'))
    system.setColor(QPalette.ColorRole.WindowText, QColor('#ffffff'))
    system.setColor(QPalette.ColorRole.Highlight, QColor('#1aebff'))
    system.setColor(QPalette.ColorRole.HighlightedText, QColor('#000000'))
    return system


THEMES = {'light': LIGHT, 'dark': DARK, 'high contrast': high_contrast_colors(black_and_white_system())}


def colors_of(image: QImage) -> Counter:
    "The colours of all pixels, for example #ffffff, and how often they occur."
    pixels = image.convertToFormat(QImage.Format.Format_RGB32).constBits().cast('I')
    return Counter({f'#{pixel & 0xFFFFFF:06x}': number for pixel, number in Counter(pixels).items()})


def drawn_contrast(widget: QWidget, area: QRect | None = None) -> float:
    "The contrast between the ground, the most frequent colour of the picture, and the colour that differs most."
    # A picture of the widget alone would have no ground where the widget is transparent.
    window = widget.window()
    area = area or widget.rect()
    image = window.grab(QRect(widget.mapTo(window, area.topLeft()), area.size())).toImage()
    pixels = colors_of(image)
    ground = pixels.most_common(1)[0][0]
    # Thin letters reach their full colour only in single pixels.
    return max(contrast(ground, color) for color in pixels)


@pytest.fixture(params=THEMES)
def every_theme(request, theme):
    theme.use(THEMES[request.param])
    yield request.param
    theme.use(LIGHT)


FILE_ROWS = [
    FileRow('new.pdf', 'Algebra', 4000, 'New', 'circle-plus', 'info', is_ticked=False),
    FileRow('changed.pdf', 'Algebra', 4000, 'Changed', 'pencil', 'warning', is_ticked=True),
    FileRow('skipped.pdf', 'Algebra', 4000, 'Always skipped', 'ban', 'muted', action='Stop', is_crossed_out=True),
    FileRow('running.pdf', 'Algebra', 4000, 'Downloading', 'download', 'info', percent=40, action='Skip'),
    FileRow('done.pdf', 'Algebra', 4000, 'Done', 'circle-check', 'success'),
    FileRow('failed.pdf', 'Algebra', 4000, 'Failed', 'circle-x', 'error'),
]


class SampleFiles(FileTableModel):
    def rowCount(self, parent=None) -> int:
        return len(FILE_ROWS)

    def file_row(self, row: int) -> FileRow:
        return FILE_ROWS[row]

    def possible_states(self) -> list[str]:
        return [file_row.state for file_row in FILE_ROWS]


@pytest.mark.parametrize('width', [320, 560, 1000], ids=['three lines', 'two lines', 'all columns'])
def test_every_file_can_be_read_in_every_state(qtbot, every_theme, width):
    table, model = FileTable(), SampleFiles()
    qtbot.addWidget(table)
    table.resize(width, 600)
    table.show_model(model)
    table.show()
    table.setFocus()
    qtbot.wait(20)
    lines_of_the_name = {_Room.ALL_COLUMNS: 1, _Room.TWO_LINES: 2, _Room.THREE_LINES: 3}
    too_low = {}
    for row, file_row in enumerate(FILE_ROWS):
        # The keyboard, a click and nothing: the current file, the file after a click, and any other one.
        for is_current in (False, True):
            table.setCurrentIndex(model.index(row if is_current else (row + 1) % len(FILE_ROWS), 1))
            for column in range(model.columnCount()):
                cell = table.visualRect(model.index(row, column)).adjusted(4, 4, -4, -4)
                is_empty = (column == model.COL_ACTION and not file_row.action) or (
                    column == model.COL_SELECT and file_row.is_ticked is None and not file_row.action
                )
                if table.isColumnHidden(column) or is_empty:
                    continue
                needed = 3 if column == model.COL_SELECT else 4.5
                # A text that can be read must not hide the one below it.
                lines = lines_of_the_name[table.room] if column == model.COL_FILENAME else 1
                height = cell.height() // lines
                for line in range(lines):
                    area = QRect(cell.x(), cell.y() + line * height, cell.width(), height)
                    measured = drawn_contrast(table.viewport(), area)
                    if measured < needed:
                        too_low[file_row.name, column, line, is_current] = round(measured, 2)
    shot(table, f'table-{every_theme.replace(" ", "-")}-{width}')

    assert too_low == {}


# An icon can hide that the text can not be read.
@pytest.mark.parametrize('icon', ['', 'download'], ids=['text', 'text and icon'])
@pytest.mark.parametrize('kind', ['', 'primary', 'danger', 'flat'])
def test_every_button_can_be_read_in_every_state(qtbot, every_theme, kind, icon):
    push_button = button('sample', 'Sample', icon, kind)
    page = QWidget()
    QVBoxLayout(page).addWidget(push_button)
    qtbot.addWidget(page)
    page.show()
    # Without the edge, which can hide that the text can not be read.
    inside = push_button.rect().adjusted(8, 6, -8, -6)
    measured = {'normal': drawn_contrast(push_button, inside)}
    without_mouse = push_button.grab().toImage()
    # The mouse can still stand there since the last test, and only a move is noticed.
    qtbot.mouseMove(push_button, QPoint(1, 1))
    qtbot.mouseMove(push_button)
    qtbot.waitUntil(lambda: push_button.grab().toImage() != without_mouse)
    measured['hover'] = drawn_contrast(push_button, inside)
    push_button.setDown(True)
    measured['pressed'] = drawn_contrast(push_button, inside)
    push_button.setDown(False)
    push_button.setEnabled(False)
    measured['disabled'] = drawn_contrast(push_button, inside)

    assert {state: value for state, value in measured.items() if value < 4.5} == {}


@pytest.mark.parametrize('kind', ['', 'primary', 'danger', 'flat'])
def test_press_on_a_button_with_the_focus_can_be_seen(shown_in_a_page, every_theme, kind):
    push_button = shown_in_a_page(button('sample', 'Sample', kind=kind))
    push_button.setFocus()
    before = push_button.grab().toImage()

    push_button.setDown(True)

    assert push_button.grab().toImage() != before


def test_every_page_can_be_read_in_every_theme(window_with_courses, qtbot, every_theme):
    too_low = {}
    for name in open_every_page(window_with_courses, qtbot):
        qtbot.wait(20)
        shot(window_with_courses, f'{name}-{every_theme.replace(" ", "-")}')
        for widget in window_with_courses.findChildren(QWidget):
            is_text = isinstance(widget, (QLabel, QCheckBox, QRadioButton, QToolButton, QPushButton))
            if is_text and widget.isVisible() and not widget.visibleRegion().isEmpty() and widget.text():
                value = drawn_contrast(widget)
                if value < 4.5:
                    too_low[name, widget.text()] = round(value, 2)

    assert too_low == {}


def test_every_tab_channel_and_menu_entry_can_be_read(window_with_courses, qtbot, every_theme):
    main_window = window_with_courses
    main_window.act_notifications.trigger()
    menu = QMenu(main_window)
    menu.addAction('Skip this time')
    qtbot.wait(20)
    channels = main_window.notifications_page.channel_list
    channels.setFocus()
    measured = {
        f'channel {row}': drawn_contrast(channels.viewport(), channels.visualRect(channels.model().index(row, 0)))
        for row in range(channels.count())
    }
    main_window.act_config.trigger()
    qtbot.wait(20)
    tab_bar = main_window.config_page.tabs.tabBar()
    measured |= {f'tab {number}': drawn_contrast(tab_bar, tab_bar.tabRect(number)) for number in range(tab_bar.count())}
    tab_bar.setFocus()
    measured['tab with the focus'] = drawn_contrast(tab_bar, tab_bar.tabRect(0))
    main_window.act_settings.trigger()
    choice = main_window.settings_page.findChild(QComboBox, 'language')
    choice.showPopup()
    entries = choice.view()
    measured['chosen language'] = drawn_contrast(entries.viewport(), entries.visualRect(entries.currentIndex()))
    choice.hidePopup()
    menu.popup(main_window.pos())
    menu.setActiveAction(menu.actions()[0])
    measured['menu entry below the mouse'] = drawn_contrast(menu, menu.actionGeometry(menu.actions()[0]))
    menu.close()

    assert {name: value for name, value in measured.items() if value < 4.5} == {}


def edge_contrast(widget: QWidget, area: QRect) -> float:
    "Between the left edge of the area and what is outside of it."
    window = widget.window()
    middle = widget.mapTo(window, QPoint(area.left(), area.center().y()))
    image = window.grab(QRect(middle - QPoint(3, 0), QSize(6, 1))).toImage()
    outside, *edge = (image.pixelColor(x, 0).name() for x in range(6))
    return max(contrast(outside, color) for color in edge)


@pytest.fixture
def shown_in_a_page(qtbot):
    pages = []

    def show(widget: QWidget) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLineEdit(objectName='other'))
        layout.addWidget(widget)
        qtbot.addWidget(page)
        pages.append(page)
        page.show()
        with qtbot.waitActive(page, timeout=2000):
            page.activateWindow()
        page.findChild(QLineEdit, 'other').setFocus()
        return widget

    return show


@pytest.mark.parametrize('kind', ['button', 'check box', 'radio button', 'line', 'text', 'choice', 'number'])
def test_the_edge_of_a_control_can_be_seen(shown_in_a_page, every_theme, kind):
    widget = shown_in_a_page(
        {
            'button': lambda: button('sample', 'Sample'),
            'check box': lambda: QCheckBox('Sample'),
            'radio button': lambda: QRadioButton('Sample'),
            'line': QLineEdit,
            'text': lambda: lines_field('Sample'),
            'choice': QComboBox,
            'number': QSpinBox,
        }[kind]()
    )
    area = widget.rect()
    parts = {
        'check box': QStyle.SubElement.SE_CheckBoxIndicator,
        'radio button': QStyle.SubElement.SE_RadioButtonIndicator,
    }
    if kind in parts:
        option = QStyleOptionButton()
        option.initFrom(widget)
        area = widget.style().subElementRect(parts[kind], option, widget)

    assert edge_contrast(widget, area) >= 3


def test_placeholders_and_messages_can_be_read(shown_in_a_page, every_theme):
    line = QLineEdit(placeholderText='https://moodle.example.com')
    shown_in_a_page(line)
    measured = {'line': drawn_contrast(line, line.rect().adjusted(8, 5, -8, -5))}
    text = shown_in_a_page(lines_field('https://moodle.example.com'))
    measured['text'] = drawn_contrast(text.viewport())
    for level in LEVELS:
        message = Message()
        message.show_text('Something happened', level)
        shown_in_a_page(message)
        measured[level] = drawn_contrast(message._label)

    assert {name: value for name, value in measured.items() if value < 4.5} == {}


def sample_navigation() -> SideNavigation:
    navigation = SideNavigation()
    navigation.add_entry(QAction('Sample', navigation), 'download')
    return navigation


def sample_tabs() -> QTabBar:
    tabs = QTabBar()
    tabs.addTab('Sample')
    tabs.addTab('Other')
    return tabs


def sample_list() -> ChannelList:
    names = ChannelList()
    names.set_entries([ChannelEntry(state.name, 'send', state) for state in ChannelState])
    names.setCurrentRow(0)
    return names


def test_state_of_every_channel_can_be_read(qtbot, every_theme):
    names = sample_list()
    qtbot.addWidget(names)
    names.show()
    measured = {}
    for row, state in enumerate(ChannelState):
        for chosen in range(len(ChannelState)):
            names.setCurrentRow(chosen)
            right_half = names.visualItemRect(names.item(row)).adjusted(names.width() * 3 // 5, 6, -6, -6)
            measured[state.name, chosen == row] = drawn_contrast(names.viewport(), right_half)

    assert {state: value for state, value in measured.items() if value < 4.5} == {}


def sample_tree() -> QTreeWidget:
    tree = QTreeWidget()
    tree.addTopLevelItems([QTreeWidgetItem(['Sample']), QTreeWidgetItem(['Other'])])
    tree.setCurrentItem(tree.topLevelItem(0))
    return tree


def sample_file_list() -> FileTable:
    table = FileTable()
    table.model_of_the_sample = SampleFiles()
    table.show_model(table.model_of_the_sample)
    table.setCurrentIndex(table.model().index(0, FileTableModel.COL_FILENAME))
    return table


# How to make each kind of control, and the part that shows the focus.
FOCUSABLE = {
    'button': (lambda: button('sample', 'Sample'), QWidget.rect),
    'primary button': (lambda: button('sample', 'Sample', kind='primary'), QWidget.rect),
    'check box': (lambda: QCheckBox('Sample'), QWidget.rect),
    'radio button': (lambda: QRadioButton('Sample'), QWidget.rect),
    'line': (QLineEdit, QWidget.rect),
    'choice': (QComboBox, QWidget.rect),
    'number': (QSpinBox, QWidget.rect),
    'navigation': (sample_navigation, QWidget.rect),
    'tabs': (sample_tabs, lambda tabs: tabs.tabRect(0)),
    'channels': (sample_list, lambda names: names.visualItemRect(names.item(0))),
    'tree': (sample_tree, lambda tree: tree.visualItemRect(tree.topLevelItem(0))),
    'files': (
        sample_file_list,
        lambda table: QRect(0, 0, table.viewport().width(), table.rowHeight(0)),
    ),
}


@pytest.mark.parametrize('kind', FOCUSABLE)
def test_the_focus_can_be_seen(shown_in_a_page, every_theme, kind):
    make, area_of = FOCUSABLE[kind]
    widget = shown_in_a_page(make())
    page = widget.window()
    if kind == 'navigation':
        widget = widget.findChild(QToolButton)
    area = area_of(widget)
    ground = widget.viewport() if isinstance(widget, QAbstractItemView) else widget
    focus = QColor(THEMES[every_theme].focus).name()

    def pixels_in_the_focus_color() -> int:
        return colors_of(ground.grab(area).toImage())[focus]

    without_focus = pixels_in_the_focus_color()
    widget.setFocus()

    # At least a line of one pixel around it.
    assert page.focusWidget() is widget
    assert pixels_in_the_focus_color() - without_focus >= area.width() + area.height()


def test_ticked_files_stand_out_in_the_dialogs(qtbot, every_theme, window_with_courses):
    dialog = OldFilesDialog(window_with_courses.config, window_with_courses.opts)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.refresh_btn.isEnabled, timeout=WAIT_MS)
    course = Course(1, 'Algebra')
    for name in ('a.pdf', 'a.pdf'):
        course.files.append(File(1, 'A', 1, 'A', '/', name, '', 1, 1, 'resource', 'file', False))
    dialog._on_files_fetched([course])
    ticked, not_ticked = (dialog.tree.topLevelItem(0).child(number) for number in range(2))
    ticked.setCheckState(0, Qt.CheckState.Checked)
    qtbot.waitUntil(dialog.action_btn.isEnabled, timeout=WAIT_MS)
    pictures = [
        dialog.tree.viewport().grab(dialog.tree.visualItemRect(item)).toImage() for item in (ticked, not_ticked)
    ]

    differing = sum(
        contrast(pictures[0].pixelColor(x, y).name(), pictures[1].pixelColor(x, y).name()) >= 3
        for x in range(60)
        for y in range(pictures[0].height())
    )

    section = dialog.tree.visualRect(dialog.tree.indexFromItem(not_ticked, 1)).adjusted(4, 4, -4, -4)

    assert drawn_contrast(dialog.tree.viewport(), section) >= 4.5
    assert dialog._ticked_files() == [course.files[0]]
    assert dialog.action_btn.text() == 'Delete (1)'
    assert differing > 100


def test_every_kind_of_a_widget_is_in_the_style_sheet_and_used(qapp):
    sheet = build_style_sheet(LIGHT, qapp.font())
    known = set(re.findall(r'\[kind="([^"]+)"\]', sheet))
    code = '\n'.join(
        path.read_text(encoding='utf-8') for path in ICON_FOLDER.parent.rglob('*.py') if path.name != 'theme.py'
    )
    literals = set(re.findall(r"'([a-z][a-z ]*)'", code))
    messages = {f'message {level}' for level in LEVELS}
    named = {
        name
        for arguments in re.findall(r'(?:set_kind|text_label)\(([^\n]*)\)', code)
        for name in re.findall(r"'([a-z][a-z ]*)'", arguments)
    }

    assert known - messages <= literals
    assert {name for name in named if name not in {'page'}} <= known | {'page'}


def test_the_theme_follows_high_contrast_and_reduced_motion_while_it_runs(qapp, theme, monkeypatch, window):
    hints = getattr(qapp.styleHints(), 'accessibility', None)
    if hints is None:
        pytest.skip('Only Qt 6.10 and later know what the user prefers')
    theme.use(None)
    monkeypatch.setattr('moodle_dl.gui.theme.prefers_high_contrast', lambda: True)
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.prefers_reduced_motion', lambda: True)

    hints().contrastPreferenceChanged.emit(Qt.ContrastPreference.HighContrast)
    colors_with_high_contrast = theme.colors
    page = window().download_page
    page._show_scanning()

    assert colors_with_high_contrast.soft == colors_with_high_contrast.background
    assert page.progress_bar.isHidden()
    monkeypatch.undo()
    theme.use(LIGHT)
