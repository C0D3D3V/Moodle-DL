"""What the GUI saves must apply to a later CLI run: save on the real pages, then run `moodle-dl` in a subprocess."""

import errno
import json
import logging
import sqlite3
import threading

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QCheckBox, QLineEdit, QTextEdit  # noqa: E402

from moodle_dl.config_kinds import Switch  # noqa: E402
from moodle_dl.config_schema import CONFIG  # noqa: E402
from moodle_dl.downloader.download_service import DownloadService  # noqa: E402
from moodle_dl.file_naming import FileNaming  # noqa: E402
from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.notifications.ntfy.ntfy_service import NtfyService  # noqa: E402
from moodle_dl.types import Course, File  # noqa: E402
from tests.conftest import make_opts, run_cli, write_config  # noqa: E402
from tests.fake_moodle import resource_module, section  # noqa: E402
from tests.gui.helpers import (
    PDF,
    WAIT_MS,
    add_course,
    shot,
    wait_for_the_end_of_the_download,
)  # noqa: E402

pytestmark = pytest.mark.gui

PRINT_RUN_OPTIONS = """
import json
import moodle_dl.main
from moodle_dl.run_options import RUN_OPTION_DEFAULTS
moodle_dl.main.run_main = lambda config, opts: print(json.dumps({n: getattr(opts, n) for n in RUN_OPTION_DEFAULTS}))
"""


@pytest.fixture
def open_page(fake_moodle, workdir, qtbot, root_log_level):
    def open_main_window_at(page_index: int, flags=(), **config_options):
        add_course(fake_moodle)
        write_config(workdir, fake_moodle, **config_options)
        main_window = MainWindow(make_opts(workdir, *flags))
        qtbot.addWidget(main_window)
        main_window.show()
        qtbot.waitUntil(lambda: main_window.download_page.start_btn.isEnabled(), timeout=WAIT_MS)
        main_window._navigate(page_index)
        return main_window

    return open_main_window_at


def run_sync(workdir, *args, prepare=''):
    result = run_cli('--path', str(workdir), *args, prepare=prepare)
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def saved_config(workdir) -> dict:
    return json.loads((workdir / 'config.json').read_text(encoding='utf-8'))


def test_telegram_saved_in_the_gui_sends_from_a_cli_run(open_page, qtbot, workdir, messenger):
    main_window = open_page(MainWindow.PAGE_NOTIFICATIONS)
    page = main_window.notifications_page
    page.telegram.token_input.setText('1:fake')
    page.telegram.chat_id_input.setText('42')
    qtbot.mouseClick(page.telegram.save_btn, Qt.MouseButton.LeftButton)

    run_sync(workdir, prepare=messenger.redirect_telegram)

    path, body = messenger.received[0]
    assert path == '/bot1:fake/sendMessage'
    assert body['chat_id'] == '42'
    assert 'intro.pdf' in body['text']


def test_discord_saved_in_the_gui_sends_from_a_cli_run(open_page, qtbot, workdir, messenger):
    page = open_page(MainWindow.PAGE_NOTIFICATIONS).notifications_page
    page.discord.webhooks_input.setPlainText(f'{messenger.url}/hook')
    qtbot.mouseClick(page.discord.save_btn, Qt.MouseButton.LeftButton)

    run_sync(workdir)

    assert [path for path, _body in messenger.received] == ['/hook']
    assert 'intro.pdf' in json.dumps(messenger.received[0][1])


def test_flat_keys_of_an_older_gui_send_from_a_cli_run(fake_moodle, workdir, messenger):
    add_course(fake_moodle)
    write_config(
        workdir,
        fake_moodle,
        telegram_token='1:fake',
        telegram_chatid='42',
        telegram_send_error_reports=False,
        discord_webhook_urls=[f'{messenger.url}/hook'],
    )

    run_sync(workdir, prepare=messenger.redirect_telegram)

    assert {path for path, _body in messenger.received} == {'/bot1:fake/sendMessage', '/hook'}


def test_notifications_page_shows_what_the_cli_wizard_saved(open_page):
    main_window = open_page(
        MainWindow.PAGE_NOTIFICATIONS,
        telegram={'token': '1:wizard', 'chat_id': '7', 'send_error_msg': True},
        discord={'webhook_urls': ['https://discord.invalid/a']},
        mail={'sender': 'a@example.org', 'server_host': 'smtp.example.org', 'server_port': '465'},
        ntfy={'topic': 'moodle'},
    )
    page = main_window.notifications_page

    assert page.telegram.token_input.text() == '1:wizard'
    assert page.telegram.chat_id_input.text() == '7'
    assert page.telegram.send_errors.isChecked()
    assert page.discord.webhooks_input.toPlainText() == 'https://discord.invalid/a'
    assert page.mail.port_spin.value() == 465
    assert page.ntfy.topic_input.text() == 'moodle'
    shot(main_window, 'notifications-telegram-configured')
    page.tabs.setCurrentIndex(1)
    shot(main_window, 'notifications-discord-configured')


CHANNELS = {
    'telegram': {'token': '1:fake', 'chat_id': '42'},
    'discord': {'webhook_urls': ['http://127.0.0.1:1/hook']},
    'mail': {'sender': 'a@example.org', 'server_host': '127.0.0.1', 'server_port': 1, 'target': 'b@example.org'},
    'ntfy': {'topic': 'moodle', 'server': 'http://127.0.0.1:1/'},
    'xmpp': {'sender': 'a@example.org', 'target': 'b@example.org'},
}


@pytest.mark.parametrize('action', ['pause', 'delete'])
def test_no_channel_is_used_after_it_was_paused_or_deleted_in_the_gui(open_page, workdir, monkeypatch, action):
    page = open_page(MainWindow.PAGE_NOTIFICATIONS, **CHANNELS).notifications_page
    monkeypatch.setattr('moodle_dl.gui.widgets.channel_panel.confirm', lambda *_args, **_kwargs: True)

    for _icon, panel in page._channels:
        (panel.pause_btn if action == 'pause' else panel.delete_btn).click()
    result = run_sync(workdir)

    assert not CHANNELS.keys() & saved_config(workdir).keys()
    assert (saved_config(workdir).get('paused_notifications') == CHANNELS) == (action == 'pause')
    # An error of a channel that can not be reached would stand here.
    assert 'failed' not in result.stderr


@pytest.mark.parametrize('is_paused', [False, True], ids=['on', 'paused'])
def test_a_download_in_the_gui_sends_nothing_to_a_paused_channel(open_page, qtbot, messenger, is_paused):
    ntfy = {'topic': 'moodle', 'server': messenger.url, 'send_error_msg': True}
    channels = {'paused_notifications': {'ntfy': ntfy}} if is_paused else {'ntfy': ntfy}
    page = open_page(MainWindow.PAGE_DOWNLOAD, **channels).download_page
    qtbot.waitUntil(page.start_btn.isVisible, timeout=WAIT_MS)

    page.start_btn.click()
    wait_for_the_end_of_the_download(qtbot, page)

    assert bool(messenger.received) != is_paused


def test_empty_channels_saved_by_an_older_gui_do_not_abort_a_cli_run(fake_moodle, workdir):
    add_course(fake_moodle)
    write_config(workdir, fake_moodle, mail={}, ntfy={}, xmpp={})

    run_sync(workdir)


def test_file_always_skipped_in_the_gui_is_not_downloaded_by_a_cli_run(open_page, qtbot, workdir):
    main_window = open_page(MainWindow.PAGE_DOWNLOAD)
    page = main_window.download_page
    model = page._preview_model
    model.setData(model.index(0, model.COL_SELECT), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
    page._show_ticks()
    qtbot.mouseClick(page.skip_bar.always_skip_btn, Qt.MouseButton.LeftButton)

    run_sync(workdir)

    assert not (workdir / 'Databases' / 'Intro' / 'intro.pdf').exists()

    page.scan_btn.click()
    qtbot.waitUntil(lambda: model.rowCount() == 1, timeout=WAIT_MS)
    assert model.is_always_skipped(0)
    assert not page.start_btn.isEnabled()
    shot(main_window, 'download-always-skipped')


def test_settings_page_values_apply_to_a_cli_run_unless_a_flag_overrides_them(open_page, workdir):
    main_window = open_page(MainWindow.PAGE_SETTINGS)
    page = main_window.settings_page
    page.spin_api_calls.setValue(3)
    page.spin_downloads.setValue(7)
    page.spin_ytdlp.setValue(6)
    page.spin_chunk.setValue(204800)
    page.cb_verbose.setChecked(True)
    page._on_save()
    shot(main_window, 'settings-saved')

    saved = run_sync(workdir, prepare=PRINT_RUN_OPTIONS)
    overridden = run_sync(workdir, '--max-parallel-downloads', '2', '--no-verbose', prepare=PRINT_RUN_OPTIONS)

    expected = {
        'max_parallel_api_calls': 3,
        'max_parallel_downloads': 7,
        'max_parallel_yt_dlp': 6,
        'download_chunk_size': 204800,
        'allow_insecure_ssl': False,
        'use_all_ciphers': False,
        'skip_cert_verify': False,
        'verbose': True,
    }
    assert json.loads(saved.stdout) == expected
    assert 'moodle-dl version' in saved.stderr
    assert json.loads(overridden.stdout) == {
        **expected,
        'max_parallel_downloads': 2,
        'max_parallel_yt_dlp': 2,
        'verbose': False,
    }
    assert 'moodle-dl version' not in overridden.stderr


def test_the_gui_itself_starts_with_the_saved_run_options(fake_moodle, workdir):
    write_config(workdir, fake_moodle, max_parallel_downloads=7)
    print_gui_options = 'import moodle_dl.gui; moodle_dl.gui.gui_main = lambda o: print(o.max_parallel_downloads)'

    result = run_sync(workdir, '--gui', prepare=print_gui_options)

    assert result.stdout.strip() == '7'


def test_extension_excluded_in_the_gui_is_not_downloaded_by_a_cli_run(open_page, workdir):
    page = open_page(MainWindow.PAGE_SETTINGS).settings_page
    page.exclude_extensions_input.setText('.exe, .PDF')
    page._on_save()

    run_sync(workdir)

    assert not (workdir / 'Databases' / 'Intro' / 'intro.pdf').exists()


@pytest.mark.parametrize('is_wanted', [True, False])
def test_choice_of_website_packages_applies_to_a_cli_run(open_page, fake_moodle, workdir, is_wanted):
    main_window = open_page(MainWindow.PAGE_CONFIG)
    page = main_window.config_page
    page.tabs.setCurrentWidget(page.options_tab)
    was_ticked = page.opt_ims_packages.isChecked()
    page.opt_ims_packages.setChecked(is_wanted)
    shot(main_window, f'courses-website-packages-{"on" if is_wanted else "off"}')
    page._on_save()
    address = fake_moodle.add_file('501/mod_imscp/content/1/a.html', b'a', 'text/html')
    file = {'type': 'file', 'filename': 'a.html', 'filepath': '/', 'filesize': 1, 'fileurl': address}
    package = {'id': 501, 'name': 'Golf', 'modname': 'imscp', 'contents': [file]}
    fake_moodle.course_contents[303].append(section(31, 'Packages', [package]))

    run_sync(workdir)

    assert was_ticked
    assert saved_config(workdir)['download_ims_packages'] is is_wanted
    assert (workdir / 'Databases' / 'Packages' / 'Golf' / 'a.html').exists() is is_wanted


def test_saving_does_not_make_a_flag_of_this_session_permanent(open_page, workdir):
    page = open_page(
        MainWindow.PAGE_SETTINGS, flags=['--skip-cert-verify', '--max-parallel-downloads', '2']
    ).settings_page

    assert page.flags_label.text().endswith('--max-parallel-downloads 2, --skip-cert-verify')
    shot(page.window(), 'settings-flags')
    page.spin_api_calls.setValue(3)
    page._on_save()

    assert saved_config(workdir)['skip_cert_verify'] is False
    assert saved_config(workdir)['max_parallel_downloads'] == 10
    assert page.opts.skip_cert_verify is True
    assert page.opts.max_parallel_downloads == 2
    assert page.opts.max_parallel_api_calls == 3


def test_the_message_about_flags_is_not_read_out_at_each_opening(open_page, monkeypatch):
    spoken = []
    monkeypatch.setattr('moodle_dl.gui.widgets.message.announce', lambda _widget, text: spoken.append(text))

    page = open_page(MainWindow.PAGE_SETTINGS, flags=['--skip-cert-verify']).settings_page
    page._on_save()

    assert page.flags_label.text().endswith('--skip-cert-verify')
    assert spoken == ['Settings saved.']


def test_an_option_changed_in_the_gui_replaces_its_flag(open_page):
    page = open_page(MainWindow.PAGE_SETTINGS, flags=['--max-parallel-downloads', '2']).settings_page

    page.spin_downloads.setValue(8)
    page._on_save()

    assert page.opts.max_parallel_downloads == 8


def test_saving_settings_keeps_quiet(open_page, root_log_level):
    page = open_page(MainWindow.PAGE_SETTINGS, flags=['--quiet']).settings_page

    page._on_save()

    assert root_log_level() == logging.ERROR


def test_a_small_max_file_size_survives_saving_other_settings(open_page, workdir):
    page = open_page(MainWindow.PAGE_SETTINGS, max_file_size=1_000_000).settings_page
    assert page.spin_max_file_size.value() == 1

    page._on_save()
    assert saved_config(workdir)['max_file_size'] == 1_000_000

    page.spin_max_file_size.setValue(3)
    page._on_save()
    assert saved_config(workdir)['max_file_size'] == 3 * 1024 * 1024


def test_bad_mail_port_does_not_hide_the_other_channels(open_page):
    page = open_page(
        MainWindow.PAGE_NOTIFICATIONS,
        mail={'sender': 'a@example.org', 'server_port': ''},
        ntfy={'topic': 'moodle'},
        xmpp={'sender': 'bot@example.org', 'target': 'me@example.org'},
    ).notifications_page

    assert page.mail.port_spin.value() == 587
    assert page.ntfy.topic_input.text() == 'moodle'
    assert page.xmpp.jid_input.text() == 'bot@example.org'


def test_saving_a_channel_keeps_its_unknown_keys(open_page, qtbot, workdir):
    page = open_page(MainWindow.PAGE_NOTIFICATIONS, ntfy={'topic': 'old', 'priority': 'high'}).notifications_page

    page.ntfy.topic_input.setText('new')
    qtbot.mouseClick(page.ntfy.save_btn, Qt.MouseButton.LeftButton)

    assert saved_config(workdir)['ntfy'] == {
        'topic': 'new',
        'priority': 'high',
        'server': '',
        'send_error_msg': False,
    }


def test_restricted_filenames_apply_to_a_download_from_the_gui(open_page, qtbot, fake_moodle, workdir):
    url = fake_moodle.add_file('9/mod_resource/content/1/uebung.pdf', PDF)
    module = resource_module(702, 'Uebung', url, '\u00dcbung 1.pdf', len(PDF), 1)
    fake_moodle.add_course(304, 'Algebra', [section(32, 'Intro', [module])])
    page = open_page(MainWindow.PAGE_DOWNLOAD, restricted_filenames=True).download_page

    qtbot.mouseClick(page.start_btn, Qt.MouseButton.LeftButton)

    wait_for_the_end_of_the_download(qtbot, page)
    names = [path.name for path in (workdir / 'Algebra').rglob('*.pdf')]
    assert len(names) == 1
    assert names[0].isascii()


def test_a_small_chunk_size_survives_saving_other_settings(open_page, workdir):
    page = open_page(MainWindow.PAGE_SETTINGS, download_chunk_size=500).settings_page

    page._on_save()

    assert saved_config(workdir)['download_chunk_size'] == 500


def test_an_unreadable_config_is_shown_instead_of_looking_like_a_first_start(qtbot, workdir, monkeypatch):
    messages = []
    monkeypatch.setattr('moodle_dl.gui.main_window.tell', lambda *_, details: messages.append(details))
    (workdir / 'config.json').write_text('{"token": "old",', encoding='utf-8')

    main_window = MainWindow(make_opts(workdir))
    qtbot.addWidget(main_window)

    assert main_window.stack.currentIndex() == MainWindow.PAGE_LOGIN
    assert len(messages) == 1
    assert 'config.json' in messages[0]


def test_restoring_a_description_keeps_the_file_skipped(open_page, qtbot, workdir):
    file_entry = '303::701::/::Intro'
    description_entry = '303::701::description::/::Intro'
    page = open_page(MainWindow.PAGE_DOWNLOAD).download_page
    course = Course(303, 'Databases', naming=FileNaming(restricted=False))
    for content_type in ('file', 'description'):
        course.files.append(File(701, 'Intro', 31, 'Intro', '/', 'Intro', '', 1, 1, 'resource', content_type, False))
    page.config.set_property('always_skip_files', [file_entry, description_entry])
    page._preview_model.set_data([course], page.config.get_always_skip_files())

    page._remove_always_skip_entries({1})

    assert saved_config(workdir)['always_skip_files'] == [file_entry]


def test_the_language_of_the_gui_is_the_language_of_a_cli_run(open_page, workdir, messenger):
    page = open_page(MainWindow.PAGE_SETTINGS, telegram={'token': '1:fake', 'chat_id': '42'}).settings_page
    page.lang_combo.setCurrentIndex(page.lang_combo.findData('de'))
    page._on_save()

    assert 'Restart Moodle-DL' in page.save_bar.message.text()
    assert saved_config(workdir)['language'] == 'de'
    run_sync(workdir, prepare=messenger.redirect_telegram)
    assert 'Neu in Databases: intro.pdf' in messenger.received[0][1]['text']


def test_a_run_of_cron_uses_the_language_that_the_gui_showed(open_page, workdir, messenger, monkeypatch):
    monkeypatch.setattr('moodle_dl.gui.main_window.language_of_system', lambda: 'de')
    open_page(MainWindow.PAGE_DOWNLOAD, telegram={'token': '1:fake', 'chat_id': '42'})
    for name in ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES', 'LANG'):
        monkeypatch.delenv(name, raising=False)

    run_sync(workdir, prepare=messenger.redirect_telegram)

    assert 'Neu in Databases: intro.pdf' in messenger.received[0][1]['text']


def test_a_saved_channel_remembers_the_language_of_the_system(open_page, workdir, monkeypatch):
    page = open_page(MainWindow.PAGE_NOTIFICATIONS).notifications_page
    monkeypatch.setattr('moodle_dl.gui.widgets.channel_panel.language_of_system', lambda: 'de')
    page.ntfy.topic_input.setText('moodle')

    page.ntfy._on_save()

    assert saved_config(workdir)['system_language'] == 'de'


def test_the_length_of_the_messages_is_saved(open_page, qtbot, workdir):
    main_window = open_page(MainWindow.PAGE_NOTIFICATIONS, complete_texts_in_notifications=True)
    page = main_window.notifications_page
    page.channel_list.setCurrentRow(page.channel_list.count() - 1)

    assert not page.length.complete_lists.isChecked()
    assert page.length.complete_texts.isChecked()
    page.length.complete_lists.setChecked(True)
    page.length.complete_texts.setChecked(False)
    qtbot.mouseClick(page.length.save_btn, Qt.MouseButton.LeftButton)

    assert saved_config(workdir)['complete_lists_in_notifications'] is True
    assert saved_config(workdir)['complete_texts_in_notifications'] is False
    shot(main_window, 'notifications-length-saved')


@pytest.mark.parametrize(
    ('ntfy', 'is_on'),
    [({}, True), ({'topic': 'moodle'}, False), ({'topic': 'moodle', 'send_error_msg': True}, True)],
)
def test_error_reports_are_on_for_a_new_channel_and_off_for_an_older_one(open_page, ntfy, is_on):
    page = open_page(MainWindow.PAGE_NOTIFICATIONS, ntfy=ntfy).notifications_page

    assert page.ntfy.send_errors.isChecked() == is_on


def test_a_test_message_uses_the_fields_that_are_not_saved_yet(open_page, qtbot, workdir, messenger):
    page = open_page(MainWindow.PAGE_NOTIFICATIONS, language='de').notifications_page
    page.discord.webhooks_input.setPlainText(f'{messenger.url}/hook')
    qtbot.mouseClick(page.discord.test_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(page.discord.test_btn.isEnabled, timeout=WAIT_MS)

    assert 'was sent' in page.discord.status.text()
    assert 'Testnachricht von Moodle-DL' in messenger.received[0][1]['content']
    assert 'discord' not in saved_config(workdir)


def test_a_download_in_the_gui_reports_failed_files(open_page, qtbot, fake_moodle, messenger, monkeypatch):
    monkeypatch.setattr('moodle_dl.gui.pages.download_page.tell', lambda *_args, **_options: None)
    ntfy = {'topic': 'moodle', 'server': messenger.url, 'send_error_msg': True}
    page = open_page(MainWindow.PAGE_DOWNLOAD, ntfy=ntfy, language='en').download_page
    fake_moodle.files.clear()

    qtbot.mouseClick(page.start_btn, Qt.MouseButton.LeftButton)

    wait_for_the_end_of_the_download(qtbot, page)
    assert messenger.received[-1][1]['title'] == 'Download failed: intro.pdf'


@pytest.fixture
def ntfy_page(open_page, messenger):
    def open_download_page():
        ntfy = {'topic': 'moodle', 'server': messenger.url, 'send_error_msg': True}
        return open_page(MainWindow.PAGE_DOWNLOAD, ntfy=ntfy, language='en').download_page

    return open_download_page


def wait_for_the_end_of_the_worker(qtbot, page) -> None:
    qtbot.waitUntil(
        lambda: page.scan_btn.isVisible() and not page._workers.is_running and not page._reports.is_running,
        timeout=WAIT_MS,
    )


def test_a_scan_in_the_gui_reports_the_error_that_ends_it(ntfy_page, qtbot, fake_moodle, messenger):
    page = ntfy_page()
    wait_for_the_end_of_the_worker(qtbot, page)
    fake_moodle.ws['core_enrol_get_users_courses'] = {'exception': 'x', 'errorcode': 'x', 'message': 'No courses today'}

    qtbot.mouseClick(page.scan_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(messenger.received), timeout=WAIT_MS)
    wait_for_the_end_of_the_worker(qtbot, page)

    assert page.panel.headline.text() == 'The scan did not work'
    assert len(messenger.received) == 1


def test_a_scan_in_the_gui_reports_an_expired_login(ntfy_page, qtbot, fake_moodle, messenger):
    page = ntfy_page()
    wait_for_the_end_of_the_worker(qtbot, page)
    fake_moodle.expire_login()

    qtbot.mouseClick(page.scan_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(messenger.received), timeout=WAIT_MS)
    wait_for_the_end_of_the_worker(qtbot, page)

    assert len(messenger.received) == 1


def scan_until_the_worker_has_ended(qtbot, page) -> None:
    qtbot.mouseClick(page.scan_btn, Qt.MouseButton.LeftButton)
    wait_for_the_end_of_the_worker(qtbot, page)


def test_the_same_error_is_sent_again_only_after_a_scan_that_worked(ntfy_page, qtbot, fake_moodle, messenger):
    page = ntfy_page()
    wait_for_the_end_of_the_worker(qtbot, page)
    courses = fake_moodle.ws['core_enrol_get_users_courses']
    failure = {'exception': 'x', 'errorcode': 'sitemaintenance', 'message': 'Later'}
    numbers_of_messages = []

    for answer in (failure, failure, courses, failure):
        fake_moodle.ws['core_enrol_get_users_courses'] = answer
        scan_until_the_worker_has_ended(qtbot, page)
        numbers_of_messages.append(len(messenger.received))

    assert numbers_of_messages == [1, 1, 1, 2]


@pytest.fixture
def silent_channel(monkeypatch):
    "Its server does not answer before the test allows it."
    is_asked, may_answer = threading.Event(), threading.Event()
    monkeypatch.setattr(NtfyService, 'deliver', lambda *_: (is_asked.set(), may_answer.wait(WAIT_MS / 1000))[0])
    is_asked.may_answer = may_answer
    yield is_asked
    may_answer.set()


def test_nobody_waits_for_the_report_of_a_failed_scan(ntfy_page, qtbot, fake_moodle, silent_channel):
    page = ntfy_page()
    wait_for_the_end_of_the_worker(qtbot, page)
    courses = fake_moodle.ws['core_enrol_get_users_courses']
    fake_moodle.ws['core_enrol_get_users_courses'] = {'exception': 'x', 'errorcode': 'x', 'message': 'No courses today'}
    page.scan_btn.click()
    qtbot.waitUntil(silent_channel.is_set, timeout=WAIT_MS)
    qtbot.waitUntil(lambda: page.panel.headline.text() == 'The scan did not work', timeout=WAIT_MS)
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    fake_moodle.ws['core_enrol_get_users_courses'] = courses

    page.scan_btn.click()
    headline_after_the_press = page.panel.headline.text()
    qtbot.waitUntil(page.start_btn.isVisible, timeout=WAIT_MS)

    assert headline_after_the_press == 'Looking for new files...'
    assert page._reports.is_running


def test_a_report_ends_after_the_channel_that_hangs_when_the_window_closes(open_page, monkeypatch, qtbot):
    is_asked, may_answer, asked = threading.Event(), threading.Event(), []

    class Service:
        def notify_about_error(self, _error):
            asked.append(self)
            is_asked.set()
            may_answer.wait(WAIT_MS / 1000)

    monkeypatch.setattr('moodle_dl.notifications.get_all_notify_services', lambda _config: [Service(), Service()])
    page = open_page(MainWindow.PAGE_DOWNLOAD).download_page
    page._on_scan_run_failed(ConnectionError('x'))
    qtbot.waitUntil(is_asked.is_set, timeout=WAIT_MS)

    page.stop_work()
    may_answer.set()
    qtbot.waitUntil(lambda: not page._reports.is_running, timeout=WAIT_MS)

    assert len(asked) == 1


def fail_for_overdue_news(monkeypatch) -> None:
    def fail(*_):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr('moodle_dl.gui.workers.is_news_overdue', fail)


def test_a_scan_that_worked_stays_one_if_overdue_news_can_not_be_read(ntfy_page, qtbot, monkeypatch):
    fail_for_overdue_news(monkeypatch)

    page = ntfy_page()
    wait_for_the_end_of_the_worker(qtbot, page)

    assert page.panel.headline.text() == '1 file to download'


def test_a_download_waits_for_overdue_news_without_naming_another_run(
    ntfy_page, qtbot, silent_channel, monkeypatch, workdir
):
    # News can only be overdue while the list has no file, unless the user takes back one that is skipped.
    monkeypatch.setattr('moodle_dl.gui.workers.is_news_overdue', lambda *_: True)
    monkeypatch.setattr('moodle_dl.gui.workers.send_news', lambda *_: NtfyService.deliver())
    page = ntfy_page()
    qtbot.waitUntil(silent_channel.is_set, timeout=WAIT_MS)
    qtbot.waitUntil(page.start_btn.isEnabled, timeout=WAIT_MS)

    page.start_btn.click()
    while_waiting = page.panel.headline.text(), page.stats_label.text(), page.stop_waiting_btn.isVisible()
    page.stop_waiting_btn.click()
    after_stop_waiting = page.panel.headline.text()
    page.start_btn.click()
    silent_channel.may_answer.set()
    wait_for_the_end_of_the_download(qtbot, page)

    assert while_waiting == ('The last run is still ending...', 'The download starts by itself after that.', True)
    assert after_stop_waiting == '1 file to download'
    assert page.panel.headline.text() == 'All files are downloaded'


def test_a_download_that_ends_with_an_error_is_in_the_log(ntfy_page, qtbot, monkeypatch, caplog):
    def fail(*_):
        raise KeyError('contents')

    page = ntfy_page()
    monkeypatch.setattr(DownloadService, 'run', fail)

    page.start_btn.click()
    wait_for_the_end_of_the_worker(qtbot, page)

    assert 'KeyError' in caplog.text
    assert 'KeyError' in page.stats_label.text()


def test_a_scan_that_the_user_stops_sends_nothing(ntfy_page, qtbot, fake_moodle, messenger, let_every_press_count):
    page = ntfy_page()
    wait_for_the_end_of_the_worker(qtbot, page)
    may_answer = threading.Event()
    failure = {'exception': 'x', 'errorcode': 'sitemaintenance', 'message': 'Later'}
    fake_moodle.ws['core_enrol_get_users_courses'] = lambda _form: (may_answer.wait(WAIT_MS / 1000), failure)[1]

    qtbot.mouseClick(page.scan_btn, Qt.MouseButton.LeftButton)
    let_every_press_count(page)
    page.stop_scan_btn.click()
    may_answer.set()
    wait_for_the_end_of_the_worker(qtbot, page)

    assert messenger.received == []


def test_a_download_in_the_gui_reports_the_error_that_ends_it(ntfy_page, qtbot, messenger, monkeypatch):
    def fail(*_):
        raise OSError(errno.ENOSPC, 'No space left on device')

    page = ntfy_page()
    monkeypatch.setattr(DownloadService, 'run', fail)

    qtbot.mouseClick(page.start_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(messenger.received), timeout=WAIT_MS)
    wait_for_the_end_of_the_worker(qtbot, page)

    assert page.panel.headline.text() == 'The download stopped with an error'
    assert len(messenger.received) == 1


def test_a_scan_without_new_files_sends_what_could_not_be_sent_before(ntfy_page, qtbot, messenger, monkeypatch):
    def fail(*_):
        raise ConnectionError('not reachable')

    page = ntfy_page()
    with monkeypatch.context() as patch:
        patch.setattr(NtfyService, 'deliver', fail)
        qtbot.mouseClick(page.start_btn, Qt.MouseButton.LeftButton)
        wait_for_the_end_of_the_download(qtbot, page)
        wait_for_the_end_of_the_worker(qtbot, page)
    received_before = list(messenger.received)

    qtbot.mouseClick(page.scan_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: page.panel.headline.text() == 'No new files', timeout=WAIT_MS)
    qtbot.waitUntil(lambda: bool(messenger.received), timeout=WAIT_MS)
    wait_for_the_end_of_the_worker(qtbot, page)
    qtbot.mouseClick(page.scan_btn, Qt.MouseButton.LeftButton)
    wait_for_the_end_of_the_worker(qtbot, page)

    assert received_before == []
    assert len(messenger.received) == 1
    assert messenger.received[0][1]['title'] == 'New in Databases: intro.pdf'


def test_settings_show_the_whole_path_of_a_folder_that_was_not_named(qtbot, workdir, fake_moodle, monkeypatch):
    monkeypatch.chdir(workdir)
    write_config(workdir, fake_moodle)
    opts = make_opts(workdir)
    opts.path = '.'
    window = MainWindow(opts)
    qtbot.addWidget(window)
    page = window.settings_page

    page.on_show()
    shown = page.download_path_input.text(), page.misc_path_input.text()
    page._on_save()

    assert shown == (str(workdir), str(workdir))
    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert not saved.get('download_path') and not saved.get('misc_files_path')


def test_each_page_saves_only_keys_and_values_of_the_schema(open_page, qtbot, workdir):
    main_window = open_page(MainWindow.PAGE_CONFIG)
    courses_page = main_window.config_page
    qtbot.waitUntil(lambda: bool(courses_page._course_checkboxes), timeout=WAIT_MS)
    for checkbox in courses_page.options_tab.findChildren(QCheckBox):
        checkbox.setChecked(True)
    courses_page._on_save()
    options_of_course = CourseOptionsDialog(main_window.config, main_window.opts, 303, 'Databases', main_window)
    options_of_course.custom_name_input.setText('DB')
    options_of_course.open_attempts_choice.setCurrentIndex(1)
    options_of_course._on_save()
    main_window._navigate(MainWindow.PAGE_SETTINGS)
    settings_page = main_window.settings_page
    settings_page.spin_max_file_size.setValue(5)
    settings_page.exclude_extensions_input.setText('mkv, png')
    settings_page.unencrypted_servers_input.setPlainText('files.uni.example')
    settings_page._on_save()
    main_window._navigate(MainWindow.PAGE_NOTIFICATIONS)
    notifications_page = main_window.notifications_page
    for panel in (getattr(notifications_page, name) for name in CHANNELS):
        for control in panel.findChildren(QLineEdit):
            control.setText('12')
        for control in panel.findChildren(QTextEdit):
            control.setPlainText('https://discord.invalid/hook')
        panel._on_save()
    notifications_page.length.save_btn.click()

    saved = saved_config(workdir)

    assert CONFIG.find_problems(saved) == []
    assert CONFIG.find_unknown_keys(saved) == []
    written = {option.key for option in CONFIG.options if option.key in saved}
    switches = {option.key for option in CONFIG.options if isinstance(option.kind, Switch)}
    links = {'write_link', 'write_url_link', 'write_webloc_link', 'write_desktop_link'}
    assert written >= {*CHANNELS, *switches - links, 'max_file_size', 'send_token_unencrypted_to', 'language'}
    assert saved['options_of_courses']['303']['overwrite_name_with'] == 'DB'
