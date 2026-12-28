"""The list of channels shows and says which channel is on."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QAccessible, QColor  # noqa: E402

from moodle_dl.gui.theme import ICON_FOLDER, LIGHT, icon_size  # noqa: E402
from tests.gui.helpers import shot  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def open_notifications(window_with_courses, qtbot):
    window_with_courses.act_notifications.trigger()
    qtbot.wait(20)
    return window_with_courses.notifications_page


def spoken_entries(page) -> list[str]:
    channels = QAccessible.queryAccessibleInterface(page.channel_list)
    return [channels.child(row).text(QAccessible.Text.Name) for row in range(channels.childCount())]


def colors_in_the_row(page, row: int) -> set[str]:
    channels = page.channel_list
    image = channels.viewport().grab(channels.visualItemRect(channels.item(row))).toImage()
    return {image.pixelColor(x, y).name() for x in range(image.width()) for y in range(image.height())}


def picture_of_the_icon(page, row: int) -> bytes:
    channels = page.channel_list
    rect = channels.visualItemRect(channels.item(row))
    image = channels.viewport().grab(QRect(rect.x(), rect.y() + 4, 12 + icon_size(), rect.height() - 8)).toImage()
    return bytes(image.constBits())


def test_a_screen_reader_hears_which_channels_are_on(open_notifications):
    page = open_notifications
    before = spoken_entries(page)

    page.ntfy.topic_input.setText('robin_moodle')
    page.ntfy.save_btn.click()
    after_saving = spoken_entries(page)
    page.ntfy.disable_btn.click()

    assert before == ['Telegram, Off', 'Discord, Off', 'Email, Off', 'ntfy, Off', 'XMPP, Off', 'Length of messages']
    assert after_saving[3] == 'ntfy, On'
    assert spoken_entries(page) == before


def test_the_state_of_a_channel_can_be_seen(open_notifications):
    page = open_notifications
    was_green = QColor(LIGHT.success).name() in colors_in_the_row(page, 3)

    page.ntfy.topic_input.setText('robin_moodle')
    page.ntfy.save_btn.click()
    shot(page.window(), 'notifications-ntfy-on')

    assert not was_green
    assert QColor(LIGHT.success).name() in colors_in_the_row(page, 3)


def test_every_entry_has_an_icon_of_its_own(open_notifications):
    page = open_notifications
    # Without the ground of the chosen entry.
    page.channel_list.clearSelection()

    pictures = {picture_of_the_icon(page, row) for row in range(page.channel_list.count())}

    assert len(pictures) == 6
    assert all((ICON_FOLDER / f'{name}.svg').is_file() for name in ('send', 'message-circle', 'mail', 'bell', 'hash'))


@pytest.mark.parametrize('font', ['normal font', 'large font'])
@pytest.mark.parametrize('width', [640, 800, 1600])
def test_no_entry_is_shortened(request, german, font, width, qtbot):
    if font == 'large font':
        request.getfixturevalue('large_font')
    page = request.getfixturevalue('open_notifications')
    page.window().resize(width, 700)
    qtbot.wait(20)
    shot(page.window(), f'notifications-german-{width}-{font.replace(" ", "-")}')

    assert spoken_entries(page)[:3] == ['Telegram, Aus', 'Discord, Aus', 'E-Mail, Aus']
    assert page.channel_list.viewport().width() >= page.channel_list.sizeHintForColumn(0)
