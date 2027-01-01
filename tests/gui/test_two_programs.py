"""Each page keeps what another program saved in config.json while the page was open."""

import json

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QCheckBox  # noqa: E402

from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def path(workdir):
    return workdir / 'config.json'


def saved_in(path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def edit(path, **changes) -> None:
    "As another program does. None removes a key."
    settings = {**saved_in(path), **changes}
    path.write_text(json.dumps({key: value for key, value in settings.items() if value is not None}), encoding='utf-8')


@pytest.fixture
def settings_page(window_with_courses):
    window_with_courses.act_settings.trigger()
    return window_with_courses.settings_page


@pytest.fixture
def courses_page(window_with_courses, qtbot):
    window_with_courses.act_config.trigger()
    page = window_with_courses.config_page
    qtbot.waitUntil(lambda: bool(page._course_checkboxes) and not page._workers.is_running, timeout=WAIT_MS)
    return page


def test_the_settings_keep_what_another_program_changed(settings_page, path):
    edit(path, max_parallel_api_calls=3, download_domains_blacklist=['ads.example'], download_books=True, token=None)
    settings_page.cb_restricted_filenames.click()

    assert settings_page.save()

    saved = saved_in(path)
    assert saved['restricted_filenames'] is True
    assert (saved['max_parallel_api_calls'], saved['download_domains_blacklist']) == (3, ['ads.example'])
    assert saved['download_books'] is True
    assert 'token' not in saved
    # The page shows it, so the next save keeps it too.
    assert settings_page.spin_api_calls.value() == 3
    assert not settings_page.has_unsaved_changes()
    assert settings_page.opts.max_parallel_api_calls == 3
    settings_page.cb_restricted_filenames.click()
    assert settings_page.save()
    assert saved_in(path)['max_parallel_api_calls'] == 3


def test_a_value_that_the_user_typed_wins(settings_page, path):
    edit(path, max_parallel_api_calls=3)
    settings_page.spin_api_calls.setValue(7)

    assert settings_page.save()

    assert saved_in(path)['max_parallel_api_calls'] == 7


def test_a_server_that_was_taken_out_by_hand_is_not_allowed_again(settings_page, path):
    settings_page.config.allow_servers_without_encryption(['files.example'])
    settings_page.discard_changes()
    edit(path, send_token_unencrypted_to=None)
    settings_page.cb_restricted_filenames.click()

    assert settings_page.save()

    assert 'send_token_unencrypted_to' not in saved_in(path)
    assert settings_page.unencrypted_servers_input.toPlainText() == ''


def test_a_damaged_file_stays_and_so_does_what_was_typed(settings_page, path):
    path.write_text('{"token": "a-token",,}', encoding='utf-8')
    settings_page.spin_api_calls.setValue(7)

    assert not settings_page.save()

    assert path.read_text(encoding='utf-8') == '{"token": "a-token",,}'
    assert settings_page.spin_api_calls.value() == 7
    message = settings_page.save_bar.message
    assert message.level == 'error'
    assert 'could not be loaded' in message.text()
    assert 'a-token' not in message.text()


def test_the_cursor_stays_if_nobody_else_changed_something(settings_page):
    field = settings_page.domain_whitelist_input
    field.setPlainText('a.example\nb.example')
    cursor = field.textCursor()
    cursor.setPosition(3)
    field.setTextCursor(cursor)

    assert settings_page.save()

    assert field.textCursor().position() == 3


def test_the_courses_keep_what_another_program_changed(courses_page, path):
    first, second = list(courses_page._course_checkboxes)
    edit(path, dont_download_course_ids=[first], download_forums=False, max_parallel_api_calls=3)
    courses_page._course_checkboxes[second].click()
    next(
        box for box in courses_page.options_tab.findChildren(QCheckBox) if box.objectName() == 'download_books'
    ).click()

    assert courses_page.save()

    saved = saved_in(path)
    assert sorted(saved['dont_download_course_ids']) == sorted([first, second])
    assert (saved['download_forums'], saved['download_books'], saved['max_parallel_api_calls']) == (False, True, 3)
    assert not courses_page._course_checkboxes[first].isChecked()
    assert not courses_page.has_unsaved_changes()


def test_a_channel_keeps_what_another_program_changed(window_with_courses, path):
    window_with_courses.config.update_notification_config('telegram', {'token': '1:old', 'chat_id': '42'})
    window_with_courses.act_notifications.trigger()
    let_qt_finish()
    panel = window_with_courses.notifications_page.telegram
    edit(path, telegram={'token': '2:new', 'chat_id': '42'})
    panel.chat_id_input.setText('43')

    assert panel.save()

    telegram = saved_in(path)['telegram']
    assert (telegram['token'], telegram['chat_id']) == ('2:new', '43')
    assert panel.token_input.text() == '2:new'
    assert not panel.has_unsaved_changes()


def test_a_channel_that_was_deleted_elsewhere_is_saved_completely(window_with_courses, path):
    window_with_courses.config.update_notification_config('telegram', {'token': '1:old', 'chat_id': '42'})
    window_with_courses.act_notifications.trigger()
    let_qt_finish()
    panel = window_with_courses.notifications_page.telegram
    edit(path, telegram=None)
    panel.chat_id_input.setText('43')

    assert panel.save()

    assert saved_in(path)['telegram'].items() >= {'token': '1:old', 'chat_id': '43'}.items()


def test_the_length_of_messages_keeps_what_another_program_changed(window_with_courses, path):
    window_with_courses.act_notifications.trigger()
    let_qt_finish()
    panel = window_with_courses.notifications_page.length
    edit(path, complete_texts_in_notifications=True)
    panel.complete_lists.click()

    assert panel.save()

    saved = saved_in(path)
    assert (saved['complete_lists_in_notifications'], saved['complete_texts_in_notifications']) == (True, True)
    assert panel.complete_texts.isChecked()


def test_the_options_of_a_course_keep_what_another_program_changed(window_with_courses, path, qtbot):
    config = window_with_courses.config
    dialog = CourseOptionsDialog(config, window_with_courses.opts, 304, 'Algebra')
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.load_sections_btn.click()
    qtbot.waitUntil(lambda: bool(dialog._section_checkboxes), timeout=WAIT_MS)
    options = {'create_directory_structure': False, 'excluded_sections': [99], 'download_open_quiz_attempts': False}
    edit(path, options_of_courses={'304': options})
    dialog._section_checkboxes[32].click()

    dialog._on_save()

    assert saved_in(path)['options_of_courses'] == {'304': {**options, 'excluded_sections': [99, 32]}}
