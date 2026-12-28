"""Icons beside headings and labels."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget  # noqa: E402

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
