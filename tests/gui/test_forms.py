"""How labels, icons and fields stand to each other."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget  # noqa: E402

from moodle_dl.gui.theme import SPACE_SMALL, info_button_size  # noqa: E402
from moodle_dl.gui.widgets.forms import Section, field  # noqa: E402
from moodle_dl.gui.widgets.info import Explanation, InfoButton  # noqa: E402

pytestmark = pytest.mark.gui


def drawn_rows(label: QLabel) -> tuple[int, int]:
    "The first and the last row of the window in which the label draws something."
    image = label.window().grab().toImage()
    place = label.mapTo(label.window(), QPoint(0, 0))
    ground = image.pixelColor(place)

    def differs(pixel: QColor) -> bool:
        return abs(pixel.lightness() - ground.lightness()) > 60

    rows = [
        y
        for y in range(place.y(), place.y() + label.height())
        if any(differs(image.pixelColor(x, y)) for x in range(place.x(), place.x() + label.width()))
    ]
    return rows[0], rows[-1]


@pytest.mark.parametrize('font', ['normal font', 'large font'])
def test_icon_of_a_heading_stands_in_the_middle_of_the_capital_letters(request, qtbot, font):
    if font == 'large font':
        request.getfixturevalue('large_font')
    page = QWidget()
    layout = QVBoxLayout(page)
    # The frame of the globe fills its picture evenly.
    layout.addWidget(Section('HEH', 'globe'))
    qtbot.addWidget(page)
    page.show()
    icon, heading = page.findChildren(QLabel)

    first_of_icon, last_of_icon = drawn_rows(icon)
    first_of_letters, last_of_letters = drawn_rows(heading)

    assert abs((first_of_icon + last_of_icon) - (first_of_letters + last_of_letters)) <= 2


def show_speed(window, width: int):
    window.resize(width, 700)
    window.act_settings.trigger()
    return window.settings_page


def top_of(page, widget) -> int:
    return widget.mapTo(page, QPoint(0, 0)).y()


def test_fields_of_a_row_stand_in_line(window_with_courses, qtbot):
    page = show_speed(window_with_courses, 1080)

    qtbot.waitUntil(lambda: top_of(page, page.spin_ytdlp) == top_of(page, page.spin_chunk) > 0)


def test_fields_stay_in_line_when_the_font_grows(window_with_courses, qtbot, qapp, theme):
    page = show_speed(window_with_courses, 1600)
    info = page.findChild(InfoButton, 'info_download_chunk_size')
    size_before = info.width()
    font_before, font = qapp.font(), qapp.font()
    font.setPointSizeF(font.pointSizeF() * 2)
    try:
        qapp.setFont(font)
        theme.apply()

        assert info.width() == info_button_size() > size_before
        qtbot.waitUntil(lambda: top_of(page, page.spin_ytdlp) == top_of(page, page.spin_chunk) > 0)
    finally:
        qapp.setFont(font_before)
        theme.apply()


def test_an_open_explanation_keeps_its_distance_to_the_field(qtbot):
    page = QWidget()
    line = QLabel('field')
    page.setLayout(field('step', 'Size of a step', line, more='Leave this as it is.'))
    qtbot.addWidget(page)
    page.show()

    page.findChild(InfoButton).click()
    qtbot.wait(20)

    frame = page.findChild(Explanation).frame
    assert top_of(page, line) - top_of(page, frame) - frame.height() == SPACE_SMALL
