"""The list of channels shows and says which channel is on."""

import json
from pathlib import Path

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QRect, Qt  # noqa: E402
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


def save_ntfy(page, topic: str = 'robin_moodle') -> None:
    page.channel_list.setCurrentRow(3)
    page.ntfy.topic_input.setText(topic)
    page.ntfy.save_btn.click()


def saved_config(page) -> dict:
    return json.loads(Path(page.config.config_path).read_text(encoding='utf-8'))


def shown_buttons(panel) -> list[str]:
    buttons = (panel.test_btn, panel.pause_btn, panel.save_btn, panel.delete_btn)
    return [button.text() for button in buttons if not button.isHidden()]


@pytest.fixture
def answer(monkeypatch):
    "Answers the question before deleting, and returns the texts that were asked."
    asked = []

    def prepare(is_accepted: bool):
        def confirm(_parent, title, text, **_buttons) -> bool:
            asked.append(f'{title} {text}')
            return is_accepted

        monkeypatch.setattr('moodle_dl.gui.widgets.channel_panel.confirm', confirm)
        return asked

    return prepare


def test_a_channel_can_be_paused_and_turned_on_again_with_the_same_data(open_notifications):
    page = open_notifications
    panel = page.ntfy
    when_off = spoken_entries(page), shown_buttons(panel)
    save_ntfy(page)
    when_on = spoken_entries(page)[3], shown_buttons(panel), panel.status.text()
    saved = saved_config(page)['ntfy']

    panel.pause_btn.setFocus()
    panel.pause_btn.click()
    shot(page.window(), 'notifications-paused')
    when_paused = spoken_entries(page)[3], shown_buttons(panel), panel.status.text()
    config_while_paused = saved_config(page)
    had_focus = page.window().focusWidget() is panel.pause_btn
    panel.pause_btn.click()

    assert when_off == (
        [
            *(f'{name}, Off, not set up' for name in ('Telegram', 'Discord', 'Email', 'ntfy', 'XMPP')),
            'Length of messages',
        ],
        ['Send a test', 'Save'],
    )
    assert when_on == (
        'ntfy, On',
        ['Send a test', 'Pause', 'Save', 'Delete data...'],
        'Saved. ntfy is on. You get a message when Moodle-DL finds something new.',
    )
    assert when_paused == (
        'ntfy, Paused',
        ['Send a test', 'Turn on', 'Save', 'Delete data...'],
        'ntfy is paused. It sends no messages and no error reports. What you filled in stays.',
    )
    assert 'ntfy' not in config_while_paused
    assert config_while_paused['paused_notifications'] == {'ntfy': saved}
    assert had_focus
    assert spoken_entries(page)[3] == 'ntfy, On'
    assert saved_config(page)['ntfy'] == saved


def test_saving_a_paused_channel_keeps_it_paused(open_notifications):
    page = open_notifications
    save_ntfy(page)
    page.ntfy.pause_btn.click()

    save_ntfy(page, 'another_topic')

    assert page.ntfy.status.text() == 'Saved. ntfy stays paused. Press Turn on to get messages.'
    assert saved_config(page)['paused_notifications']['ntfy']['topic'] == 'another_topic'
    assert 'ntfy' not in saved_config(page)


def test_pausing_neither_saves_nor_loses_what_was_typed(open_notifications):
    page = open_notifications
    save_ntfy(page)
    page.ntfy.topic_input.setText('not_saved_yet')

    page.ntfy.pause_btn.click()

    assert page.ntfy.status.text().endswith('Your changes are not saved yet.')
    assert page.ntfy.topic_input.text() == 'not_saved_yet'
    assert saved_config(page)['paused_notifications']['ntfy']['topic'] == 'robin_moodle'


def test_saving_turns_a_channel_on_whose_paused_data_were_not_complete(open_notifications):
    page = open_notifications
    page.config.set_property('paused_notifications', {'ntfy': {'server': 'https://ntfy.invalid'}})
    page.on_show()

    save_ntfy(page)

    assert page.ntfy.status.text().startswith('Saved. ntfy is on.')
    assert spoken_entries(page)[3] == 'ntfy, On'
    assert saved_config(page)['ntfy']['topic'] == 'robin_moodle'


def test_a_result_goes_away_with_the_next_change(open_notifications):
    page = open_notifications
    save_ntfy(page)

    page.ntfy.topic_input.setText('a')
    while_on = page.ntfy.status.text()
    page.ntfy.save_btn.click()
    page.ntfy.pause_btn.click()
    page.ntfy.save_btn.click()
    page.ntfy.send_errors.click()
    while_paused = page.ntfy.status.text()
    page.length.save_btn.click()
    page.length.complete_texts.click()

    assert while_on == ''
    assert while_paused.startswith('ntfy is paused.')
    assert page.length.status.text() == ''


def test_a_failed_test_of_a_paused_channel_ends_with_a_line_of_its_own(open_notifications):
    page = open_notifications
    save_ntfy(page)
    page.ntfy.pause_btn.click()

    page.ntfy._on_test_failed('url: /sendMessage')

    assert page.ntfy.status.text() == 'The test did not work: url: /sendMessage\nntfy stays paused.'


def test_the_page_says_that_a_change_was_not_written(open_notifications, monkeypatch, answer):
    page = open_notifications
    save_ntfy(page)
    before = saved_config(page)

    def fail(*_args):
        raise PermissionError(13, 'Permission denied')

    monkeypatch.setattr('moodle_dl.config.ConfigHelper._write', fail)
    answer(True)
    said = []
    for button in (page.ntfy.pause_btn, page.ntfy.save_btn, page.ntfy.delete_btn, page.length.save_btn):
        page.ntfy.status.clear()
        page.length.status.clear()
        button.click()
        said.append(page.ntfy.status.text() or page.length.status.text())

    assert [text.partition('.')[0] for text in said] == ['This could not be saved'] * 4
    assert spoken_entries(page)[3] == 'ntfy, On'
    assert page.ntfy.topic_input.text() == 'robin_moodle'
    assert shown_buttons(page.ntfy)[1] == 'Pause'
    assert saved_config(page) == before


def test_the_page_says_once_that_paused_channels_are_damaged_and_until_they_are_not(open_notifications):
    page = open_notifications
    was_hidden = page.damage.isHidden()
    page.config.set_property('paused_notifications', [{'telegram': {'token': '1:fake'}}])

    page.on_show()
    shot(page.window(), 'notifications-damaged')
    text = page.damage.text()
    texts_of_the_channels = {panel.status.text() for _icon, panel in page._channels}
    save_ntfy(page)
    text_after_a_save = page.damage.text()
    page.ntfy.pause_btn.click()

    assert was_hidden
    assert text.startswith('Your paused channels cannot be read, because config.json is damaged. Repair the file, or')
    assert texts_of_the_channels == {''}
    assert text_after_a_save == text
    assert page.damage.isHidden()
    assert '1:fake' in Path(f'{page.config.config_path}.broken').read_text(encoding='utf-8')
    assert page.ntfy.status.text().startswith('ntfy is paused.')


def test_a_paused_channel_says_so_when_the_page_is_opened(open_notifications, monkeypatch):
    page = open_notifications
    save_ntfy(page)
    page.ntfy.pause_btn.click()
    said = []
    monkeypatch.setattr('moodle_dl.gui.widgets.message.announce', lambda _widget, text: said.append(text))

    page.on_show()

    assert page.ntfy.status.text().startswith('ntfy is paused.')
    # The list has already said it.
    assert said == []
    assert page.ntfy.topic_input.text() == 'robin_moodle'


@pytest.mark.parametrize('is_paused', [False, True], ids=['on', 'paused'])
def test_deleting_asks_first_and_then_removes_the_data(open_notifications, answer, is_paused):
    page = open_notifications
    save_ntfy(page)
    if is_paused:
        page.ntfy.pause_btn.click()
    before = saved_config(page)

    asked = answer(False)
    page.ntfy.delete_btn.click()
    after_no = saved_config(page), page.ntfy.topic_input.text()
    answer(True)
    page.ntfy.delete_btn.click()

    assert after_no == (before, 'robin_moodle')
    assert asked[0].startswith('Delete the data of ntfy?')
    assert ('use Pause' in asked[0]) != is_paused
    assert not {'ntfy', 'paused_notifications'} & saved_config(page).keys()
    assert page.ntfy.topic_input.text() == ''
    assert page.window().focusWidget() is page.ntfy.topic_input
    assert spoken_entries(page)[3] == 'ntfy, Off, not set up'
    assert shown_buttons(page.ntfy) == ['Send a test', 'Save']


def test_incomplete_data_count_as_off_and_can_be_deleted(open_notifications):
    page = open_notifications
    page.config.set_property('telegram', {'token': '1:fake'})

    page.on_show()

    assert spoken_entries(page)[0] == 'Telegram, Off, not set up'
    assert page.telegram.token_input.text() == '1:fake'
    assert shown_buttons(page.telegram) == ['Send a test', 'Save', 'Delete data...']


def test_the_state_of_a_channel_can_be_seen(open_notifications):
    page = open_notifications
    green = QColor(LIGHT.success).name()
    was_green = green in colors_in_the_row(page, 3)

    save_ntfy(page)
    shot(page.window(), 'notifications-ntfy-on')
    is_green = green in colors_in_the_row(page, 3)
    page.ntfy.pause_btn.click()

    assert not was_green
    assert is_green
    assert green not in colors_in_the_row(page, 3)


def test_the_save_key_saves_what_is_open(open_notifications, qtbot):
    page = open_notifications
    with qtbot.waitActive(page.window(), timeout=2000):
        page.window().activateWindow()
    page.channel_list.setCurrentRow(5)
    page.length.complete_lists.setChecked(True)

    qtbot.keyClick(page.length.complete_lists, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)

    assert saved_config(page)['complete_lists_in_notifications'] is True


def test_a_narrow_page_has_one_field_in_place_of_the_list(large_font, open_notifications, qtbot):
    page = open_notifications
    page.window().resize(800, 600)
    qtbot.waitUntil(page.channel_choice.isVisible)
    save_ntfy(page)

    page.channel_choice.setFocus()
    page.channel_choice.setCurrentIndex(3)
    entries = [page.channel_choice.itemText(number) for number in range(page.channel_choice.count())]
    was_hidden = page.channel_list.isHidden()
    page.window().resize(1600, 900)
    qtbot.waitUntil(page.channel_list.isVisible)

    assert was_hidden
    assert entries == ['Telegram: Off', 'Discord: Off', 'Email: Off', 'ntfy: On', 'XMPP: Off', 'Length of messages']
    assert page.open_panel() is page.ntfy
    assert page.window().focusWidget() is page.channel_list
    assert page.channel_choice.isHidden() or not page.channel_choice.isVisible()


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

    assert spoken_entries(page)[:3] == [
        f'{name}, Aus, nicht eingerichtet' for name in ('Telegram', 'Discord', 'E-Mail')
    ]
    if page.channel_list.isVisible():
        assert page.channel_list.viewport().width() >= page.channel_list.sizeHintForColumn(0)
    else:
        assert page.channel_choice.width() >= page.channel_choice.sizeHint().width()
