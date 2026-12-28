"""Colours, icons and the style sheet: one place, enough contrast, and the look follows the system."""

import re

import pytest

pytest.importorskip('PySide6')

from PySide6.QtGui import QColor, QPalette  # noqa: E402
from PySide6.QtWidgets import QLabel, QPushButton  # noqa: E402

from moodle_dl.gui.icon_loader import set_icon  # noqa: E402
from moodle_dl.gui.theme import (  # noqa: E402
    CONTROL_PAIRS,
    DARK,
    ICON_FOLDER,
    LIGHT,
    TEXT_PAIRS,
    Colors,
    build_style_sheet,
    high_contrast_colors,
)

pytestmark = pytest.mark.gui


def luminance(color: str) -> float:
    "WCAG 2.2, relative luminance"
    channels = [int(color[start : start + 2], 16) / 255 for start in (1, 3, 5)]
    red, green, blue = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: str, second: str) -> float:
    darker, lighter = sorted((luminance(first), luminance(second)))
    return (lighter + 0.05) / (darker + 0.05)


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

    assert drawn.pop('check') == colors.on_accent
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
