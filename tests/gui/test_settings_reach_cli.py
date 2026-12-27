"""What the GUI saves must apply to a later CLI run: save on the real pages, then run `moodle-dl` in a subprocess."""

import json
import re

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402
from pytest_httpserver import HTTPServer  # noqa: E402
from werkzeug import Request, Response  # noqa: E402

from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from tests.conftest import run_cli, write_config  # noqa: E402
from tests.gui.test_main_window import (  # noqa: E402, F401
    WAIT_MS,
    add_course,
    isolated_qt_settings,
    shot,
    window,
)

pytestmark = pytest.mark.gui

PRINT_RUN_OPTIONS = """
import json
import moodle_dl.main
from moodle_dl.run_options import RUN_OPTION_DEFAULTS
moodle_dl.main.run_main = lambda config, opts: print(json.dumps({n: getattr(opts, n) for n in RUN_OPTION_DEFAULTS}))
"""


class FakeMessenger:
    "Answers like the Telegram bot API and a Discord webhook, and records what it receives."

    def __init__(self, server: HTTPServer):
        self.url = server.url_for('').rstrip('/')
        self.received = []
        server.expect_request(re.compile('.*')).respond_with_handler(self._handle)

    def _handle(self, request: Request) -> Response:
        body = request.get_json() if request.is_json else request.form.to_dict()
        self.received.append((request.path, body))
        return Response(json.dumps({'ok': True}), status=200, content_type='application/json')

    @property
    def redirect_telegram(self) -> str:
        return (
            'from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter;'
            f'TelegramShooter.API_URL = {self.url!r}'
        )


@pytest.fixture
def messenger():
    with HTTPServer(host='localhost', port=0) as server:
        yield FakeMessenger(server)


@pytest.fixture
def open_page(window, fake_moodle, workdir, qtbot, monkeypatch):  # noqa: F811
    monkeypatch.setattr(QMessageBox, 'information', lambda *_args: None)

    def open_main_window_at(page_index: int, **config_options):
        add_course(fake_moodle)
        write_config(workdir, fake_moodle, **config_options)
        main_window = window()
        qtbot.waitUntil(lambda: main_window.download_page.start_btn.isEnabled(), timeout=WAIT_MS)
        main_window._navigate(page_index)
        return main_window

    return open_main_window_at


def run_sync(workdir, *args, prepare=''):
    result = run_cli('--path', str(workdir), *args, prepare=prepare)
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def test_telegram_saved_in_the_gui_sends_from_a_cli_run(open_page, qtbot, workdir, messenger):
    main_window = open_page(MainWindow.PAGE_NOTIFICATIONS)
    page = main_window.notifications_page
    page.tg_token_input.setText('1:fake')
    page.tg_chat_id_input.setText('42')
    qtbot.mouseClick(page.tg_save_btn, Qt.MouseButton.LeftButton)

    run_sync(workdir, prepare=messenger.redirect_telegram)

    path, body = messenger.received[0]
    assert path == '/bot1:fake/sendMessage'
    assert body['chat_id'] == '42'
    assert 'intro.pdf' in body['text']


def test_discord_saved_in_the_gui_sends_from_a_cli_run(open_page, qtbot, workdir, messenger):
    page = open_page(MainWindow.PAGE_NOTIFICATIONS).notifications_page
    page.dc_webhooks_input.setPlainText(f'{messenger.url}/hook')
    qtbot.mouseClick(page.dc_save_btn, Qt.MouseButton.LeftButton)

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

    assert page.tg_token_input.text() == '1:wizard'
    assert page.tg_chat_id_input.text() == '7'
    assert page.tg_send_errors.isChecked()
    assert page.dc_webhooks_input.toPlainText() == 'https://discord.invalid/a'
    assert page.mail_port_spin.value() == 465
    assert page.ntfy_topic_input.text() == 'moodle'
    shot(main_window, 'notifications-telegram-configured')
    page.tabs.setCurrentIndex(1)
    shot(main_window, 'notifications-discord-configured')


def test_cli_run_succeeds_after_every_channel_was_disabled_in_the_gui(open_page, qtbot, workdir):
    page = open_page(MainWindow.PAGE_NOTIFICATIONS).notifications_page
    for button in (
        page.tg_disable_btn,
        page.dc_disable_btn,
        page.mail_disable_btn,
        page.ntfy_disable_btn,
        page.xmpp_disable_btn,
    ):
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)

    run_sync(workdir)


def test_empty_channels_saved_by_an_older_gui_do_not_abort_a_cli_run(fake_moodle, workdir):
    add_course(fake_moodle)
    write_config(workdir, fake_moodle, mail={}, ntfy={}, xmpp={})

    run_sync(workdir)


def test_file_always_skipped_in_the_gui_is_not_downloaded_by_a_cli_run(open_page, qtbot, workdir):
    main_window = open_page(MainWindow.PAGE_DOWNLOAD)
    page = main_window.download_page
    model = page._preview_model
    model.setData(model.index(0, model.COL_SELECT), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
    page._update_skip_buttons_enabled()
    qtbot.mouseClick(page.always_skip_selected_btn, Qt.MouseButton.LeftButton)

    run_sync(workdir)

    assert not (workdir / 'Databases' / 'Intro' / 'intro.pdf').exists()

    page._on_scan()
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
