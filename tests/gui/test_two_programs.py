"""Each page keeps what another program saved in config.json while the page was open."""

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QCheckBox  # noqa: E402

from moodle_dl import config_file  # noqa: E402
from moodle_dl.failures import ExpiredLoginError  # noqa: E402
from moodle_dl.file_lock import FileLock  # noqa: E402
from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from moodle_dl.gui.pages import download_page  # noqa: E402
from moodle_dl.gui.pages import settings_page as settings_page_module  # noqa: E402
from tests.config_on_disk import edit, saved_in  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, open_ways, wait_for_the_login  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def path(workdir):
    return workdir / 'config.json'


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


def test_the_settings_show_the_folders_and_the_size_of_another_program(settings_page, path, tmp_path):
    folders = {'download_path': str(tmp_path / 'files'), 'misc_files_path': str(tmp_path / 'database')}
    edit(path, max_file_size=5 * 1024 * 1024, **folders)
    settings_page.cb_restricted_filenames.click()

    assert settings_page.save()

    assert saved_in(path).items() >= {'max_file_size': 5 * 1024 * 1024, **folders}.items()
    assert settings_page.spin_max_file_size.value() == 5
    assert settings_page.download_path_input.text() == folders['download_path']
    assert settings_page.misc_path_input.text() == folders['misc_files_path']
    assert not settings_page.has_unsaved_changes()
    settings_page.spin_max_file_size.setValue(0)
    assert settings_page.save()
    assert saved_in(path)['max_file_size'] == 0


def test_a_lock_that_is_held_too_long_is_an_error_and_keeps_what_was_typed(settings_page, path, monkeypatch):
    monkeypatch.setattr(config_file, '_LONGEST_WAIT_SECONDS', 0.05)
    before = path.read_bytes()
    lock = FileLock(path.with_name('config.json.lock'))
    assert lock.try_acquire()
    settings_page.spin_api_calls.setValue(7)
    try:
        assert not settings_page.save()
    finally:
        lock.release()

    assert path.read_bytes() == before
    assert settings_page.save_bar.message.level == 'error'
    assert settings_page.has_unsaved_changes()
    assert settings_page.save()
    assert saved_in(path)['max_parallel_api_calls'] == 7


def test_a_damaged_file_stays_also_after_a_scan_has_seen_it(settings_page, path):
    settings_page.config.allow_servers_without_encryption(['files.example'])
    settings_page.discard_changes()
    damaged = '{"moodle_domain": "moodle.example",,}'
    path.write_text(damaged, encoding='utf-8')
    with pytest.raises(settings_page.config.NoConfigError):
        settings_page.config.load()
    settings_page.cb_restricted_filenames.click()

    assert not settings_page.save()

    assert path.read_text(encoding='utf-8') == damaged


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
    assert '(config.json) is damaged' in message.text()
    assert message.text().endswith('line 1 column 21 (char 20)')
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


LOGINS = {
    'telegram': ({'token': '1:a', 'chat_id': '1'}, 'chat_id_input'),
    'discord': ({'webhook_urls': ['https://a.example']}, 'webhooks_input'),
    'mail': (
        {
            'sender': 'me@a.example',
            'server_host': 'smtp.a.example',
            'server_port': 1,
            'username': 'a',
            'password': 'pa',
            'target': 'you@a.example',
        },
        'password_input',
    ),
    'ntfy': ({'topic': 'a', 'server': 'https://a.example'}, 'topic_input'),
    'xmpp': ({'sender': 'me@a.example', 'password': 'pa', 'target': 'you@a.example'}, 'password_input'),
}


@pytest.fixture(params=LOGINS)
def channel(request, window_with_courses, path):
    "The panel shows the login A. Meanwhile another program saves the login B in all its fields."
    login, _ = LOGINS[request.param]
    window_with_courses.config.update_notification_config(request.param, {**login, 'send_error_msg': True})
    window_with_courses.act_notifications.trigger()
    let_qt_finish()
    of_others = {
        key: [f'{value[0]}/b'] if isinstance(value, list) else value + 1 if isinstance(value, int) else f'{value}.b'
        for key, value in login.items()
    }
    edit(path, **{request.param: {**of_others, 'send_error_msg': True}})
    return getattr(window_with_courses.notifications_page, request.param), login, of_others


def test_a_channel_never_joins_two_logins(channel, path):
    "Otherwise the next message could send the new password of one server to the other one."
    panel, login, _ = channel
    field = getattr(panel, LOGINS[panel.config_key][1])
    field.setText('typed')

    assert panel.save()

    saved = saved_in(path)[panel.config_key]
    changed = {key for key, value in login.items() if saved[key] != value}
    assert len(changed) == 1
    assert 'typed' in str(saved[changed.pop()])


def test_a_channel_keeps_the_login_of_another_program(channel, path):
    panel, _, of_others = channel
    panel.send_errors.click()

    assert panel.save()

    assert saved_in(path)[panel.config_key] == {**of_others, 'send_error_msg': False}
    assert panel.settings() == {**of_others, 'send_error_msg': False}
    assert not panel.has_unsaved_changes()


def test_the_courses_show_a_public_course_of_another_program(courses_page, path):
    edit(path, download_public_course_ids=[77])
    next(iter(courses_page._course_checkboxes.values())).click()

    assert courses_page.save()

    assert saved_in(path)['download_public_course_ids'] == [77]
    assert [row.course_id for row in courses_page.public_courses.rows] == [77]


def test_a_channel_that_was_deleted_elsewhere_is_saved_completely(window_with_courses, path):
    window_with_courses.config.update_notification_config('telegram', {'token': '1:old', 'chat_id': '42'})
    window_with_courses.act_notifications.trigger()
    let_qt_finish()
    panel = window_with_courses.notifications_page.telegram
    edit(path, telegram=None)
    panel.chat_id_input.setText('43')

    assert panel.save()

    assert saved_in(path)['telegram'].items() >= {'token': '1:old', 'chat_id': '43'}.items()


def test_a_channel_that_was_deleted_elsewhere_does_not_come_back_with_its_old_login(window_with_courses, path):
    window_with_courses.config.update_notification_config('telegram', {'token': '1:old', 'chat_id': '42'})
    window_with_courses.act_notifications.trigger()
    let_qt_finish()
    panel = window_with_courses.notifications_page.telegram
    edit(path, telegram=None)
    panel.send_errors.click()

    panel.save_btn.click()

    assert 'telegram' not in saved_in(path)
    assert panel.chat_id_input.text() == ''
    assert panel.status.text() == 'Deleted. Telegram is off.'
    assert not panel.has_unsaved_changes()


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


@pytest.fixture
def window_without_checks(window_with_courses, path):
    "config.json switches the check of the certificate off, and the window knows it."
    edit(path, skip_cert_verify=True)
    window_with_courses.login_page._load_config()
    assert window_with_courses.opts.skip_cert_verify
    return window_with_courses


def withdraw_by_hand(path):
    edit(path, skip_cert_verify=False)


def damage(path):
    path.write_text('{"skip_cert_verify": true,,}', encoding='utf-8')


@pytest.mark.parametrize('change', [withdraw_by_hand, damage])
@pytest.mark.parametrize('is_page_open', [False, True])
def test_the_next_login_checks_the_connection_as_the_file_says_now(
    window_without_checks, path, qtbot, fake_moodle, change, is_page_open
):
    window = window_without_checks
    if is_page_open:
        window.ask_for_new_login(ExpiredLoginError())
        wait_for_the_login(window.login_page, qtbot)
        assert window.opts.skip_cert_verify
    change(path)

    if is_page_open:
        open_ways(window.login_page, qtbot, fake_moodle.base_url)
    else:
        window.ask_for_new_login(ExpiredLoginError())
        wait_for_the_login(window.login_page, qtbot)

    assert not window.opts.skip_cert_verify


def test_a_flag_still_counts_for_a_login_with_a_damaged_file(window_without_checks, path, qtbot):
    window_without_checks.opts.command_line_options['skip_cert_verify'] = True
    damage(path)

    window_without_checks.ask_for_new_login(ExpiredLoginError())
    wait_for_the_login(window_without_checks.login_page, qtbot)

    assert window_without_checks.opts.skip_cert_verify


def test_a_list_is_not_downloaded_if_the_login_page_found_other_settings(
    window_with_courses, path, qtbot, fake_moodle, workdir
):
    page = window_with_courses.download_page
    scans = len(fake_moodle.calls_of('core_enrol_get_users_courses'))
    edit(path, dont_download_course_ids=[304])
    window_with_courses.ask_for_new_login(ExpiredLoginError())
    wait_for_the_login(window_with_courses.login_page, qtbot)
    window_with_courses.login_page.back_to_files_wanted.emit()

    page.start_btn.click()
    qtbot.waitUntil(lambda: page.start_btn.isEnabled() and not page._workers.is_running, timeout=WAIT_MS)

    assert len(fake_moodle.calls_of('core_enrol_get_users_courses')) == scans + 1
    assert not list(workdir.rglob('sheet.pdf'))


@pytest.fixture
def log_changes(monkeypatch):
    "Whether the log was set to be detailed, each time"
    changes = []
    for page in (download_page, settings_page_module):
        monkeypatch.setattr(page, 'set_log_verbosity', lambda opts: changes.append(opts.verbose))
    return changes


def scan_again(window, qtbot):
    page = window.download_page
    page.scan_btn.click()
    qtbot.waitUntil(lambda: page.scan_btn.isEnabled() and not page._workers.is_running, timeout=WAIT_MS)


def test_the_log_gets_as_detailed_as_the_file_says_also_if_the_login_page_read_it_first(
    window_with_courses, path, qtbot, log_changes
):
    edit(path, verbose=True)
    window_with_courses.ask_for_new_login(ExpiredLoginError())
    wait_for_the_login(window_with_courses.login_page, qtbot)
    window_with_courses.login_page.back_to_files_wanted.emit()

    scan_again(window_with_courses, qtbot)

    assert log_changes[-1:] == [True]


def test_the_log_gets_as_detailed_as_the_file_says_also_after_a_save_in_the_settings(
    window_with_courses, settings_page, path, qtbot, log_changes
):
    settings_page.cb_verbose.click()
    assert settings_page.save()
    assert log_changes == [True]
    edit(path, verbose=False)

    window_with_courses.act_download.trigger()
    page = window_with_courses.download_page
    qtbot.waitUntil(lambda: len(log_changes) > 1 and not page._workers.is_running, timeout=WAIT_MS)

    assert log_changes[-1] is False


@pytest.mark.parametrize('is_wanted', [False, True])
def test_the_choice_of_website_packages_of_another_program_stays(courses_page, path, is_wanted):
    edit(path, download_ims_packages=not is_wanted)
    courses_page.config.load()
    courses_page.discard_changes()
    edit(path, download_ims_packages=is_wanted)
    courses_page.opt_books.click()

    assert courses_page.save()

    assert saved_in(path)['download_ims_packages'] is is_wanted
    assert courses_page.opt_ims_packages.isChecked() is is_wanted
