"""Icons beside headings and labels."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget  # noqa: E402

from moodle_dl.gui.icon_loader import set_icon  # noqa: E402
from moodle_dl.gui.widgets.adaptive import TextLabel  # noqa: E402
from moodle_dl.gui.widgets.forms import Section  # noqa: E402
from moodle_dl.gui.widgets.info import InfoButton  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.mark.parametrize('font', ['normal font', 'large font'])
def test_icon_of_a_heading_stands_beside_its_first_line(request, qtbot, font):
    if font == 'large font':
        request.getfixturevalue('large_font')
    page = QWidget()
    QVBoxLayout(page).addWidget(Section('A heading that is so long that it needs a second line', 'globe'))
    qtbot.addWidget(page)
    page.resize(260, 200)
    page.show()
    icon, heading = page.findChildren(QLabel)

    middle_of_the_icon = icon.y() + icon.contentsRect().center().y()

    assert heading.y() < middle_of_the_icon < heading.y() + heading.fontMetrics().height()


def test_info_icon_grows_with_the_font(window_with_courses, qapp, theme):
    info = window_with_courses.settings_page.findChild(InfoButton, 'info_download_chunk_size')
    size_before = info.width()
    font_before, font = qapp.font(), qapp.font()
    font.setPointSizeF(font.pointSizeF() * 2)
    try:
        qapp.setFont(font)
        theme.apply()

        assert info.width() > size_before
    finally:
        qapp.setFont(font_before)
        theme.apply()


def test_a_label_is_as_high_as_a_new_one_after_every_change(qtbot):
    long_text = 'This text needs several lines in a narrow label, and only one in a wide label. ' * 2

    def show(label: TextLabel, text: str, width: int, points: int) -> int:
        font = label.font()
        font.setPointSize(points)
        label.setFont(font)
        label.resize(width, 50)
        label.setText(text)
        return label.minimumHeight()

    label = TextLabel()
    qtbot.addWidget(label)
    looks = [(long_text, 200, 10), (long_text, 200, 20), (long_text, 2000, 10), ('short', 200, 10)]
    heights = []
    for look in [*looks, *looks]:
        new_label = TextLabel()
        qtbot.addWidget(new_label)
        heights.append((show(label, *look), show(new_label, *look)))

    assert [height for height, _of_a_new_label in heights] == [height for _height, height in heights]
    narrow, narrow_with_large_font, wide, short = (height for height, _of_a_new_label in heights[: len(looks)])
    assert narrow_with_large_font > narrow > wide == short


def test_an_icon_is_drawn_once_for_all_buttons_with_the_same_look(qtbot):
    def icon(*look) -> int:
        button = QPushButton()
        qtbot.addWidget(button)
        set_icon(button, *look)
        return button.icon().cacheKey()

    first = icon('search', 'ink')

    assert icon('search', 'ink') == first
    assert len({first, icon('search', 'error'), icon('ban', 'ink'), icon('search', 'ink', True)}) == 4
