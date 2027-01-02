"""The command in post_sync_command, in the window."""

import sys

import pytest

pytest.importorskip('PySide6', reason='GUI dependencies not installed')

from PySide6.QtCore import Qt  # noqa: E402

from moodle_dl.core import post_sync_command  # noqa: E402
from moodle_dl.gui import workers  # noqa: E402
from moodle_dl.gui.pages.download_page import Phase  # noqa: E402
from moodle_dl.gui.widgets.command_after_download import CommandState  # noqa: E402
from moodle_dl.notifications.telegram.telegram_service import TelegramService  # noqa: E402
from tests.gui.helpers import WAIT_MS, shot  # noqa: E402
from tests.waiting import LIMIT_SECONDS  # noqa: E402

pytestmark = pytest.mark.gui

COMMAND_THAT_WAITS = """
import os, sys, time
open({started!r}, 'x').close()
last_moment = time.monotonic() + {limit}
while not os.path.exists({may_end!r}) and time.monotonic() < last_moment:
    time.sleep(0.01)
{code}
"""


class WaitingCommand:
    "A script of the user that ends when the test lets it"

    def __init__(self, folder):
        self._folder = folder
        self._started, self._may_end = folder / 'command has started', folder / 'command may end'
        self.entry = ''

    def write(self, code=''):
        script = self._folder / 'save-history.py'
        script.write_text(
            COMMAND_THAT_WAITS.format(
                started=str(self._started), may_end=str(self._may_end), limit=LIMIT_SECONDS, code=code
            ),
            encoding='utf-8',
        )
        self.entry = f'"{sys.executable}" "{script}" --password geheim'

    def has_started(self):
        return self._started.exists()

    def let_it_end(self):
        self._may_end.touch()


@pytest.fixture
def command(tmp_path):
    command = WaitingCommand(tmp_path)
    command.write()
    yield command
    command.let_it_end()


@pytest.fixture
def announced(monkeypatch):
    texts = []
    for module in ('pages.download_page', 'widgets.message'):
        monkeypatch.setattr(f'moodle_dl.gui.{module}.announce', lambda _widget, text: texts.append(text))
    return texts


@pytest.fixture
def channel(monkeypatch):
    messages = []
    monkeypatch.setattr(TelegramService, 'deliver', lambda _self, items: messages.append(' '.join(map(str, items))))
    return messages


@pytest.fixture
def page_with(window_with_courses, qtbot):
    "The page after a scan that found two files, with this post_sync_command in config.json."

    def find_files(entry, **options):
        page = window_with_courses.download_page
        for key, value in {'post_sync_command': entry, **options}.items():
            page.config.set_property(key, value)
        page.scan_btn.click()
        qtbot.waitUntil(lambda: page._phase is Phase.PREVIEW and not page._workers.is_running, timeout=WAIT_MS)
        return page

    return find_files


def details(page):
    return page.panel.details.text()


def buttons(page):
    return {run_button.text() for run_button in page._run_buttons if not run_button.isHidden()}


def wait_for_the_end(qtbot, page):
    qtbot.waitUntil(lambda: page._phase is Phase.DONE and not page._workers.is_running, timeout=WAIT_MS)


def wait_until_it_is_shown(qtbot, page):
    qtbot.waitUntil(lambda: 'is still running' in details(page), timeout=WAIT_MS)


def download_until_the_command_is_shown(qtbot, page):
    page.start_btn.setFocus()
    page.start_btn.click()
    wait_until_it_is_shown(qtbot, page)


@pytest.mark.parametrize(
    ('entry', 'has_sentence'), [('sh backup.sh', True), ('', False), (None, False), ('sh "', False), (5, False)]
)
def test_page_names_the_command_before_the_download(page_with, entry, has_sentence):
    page = page_with(entry)

    sentence = 'When the files are there, the command sh from config.json runs.'
    assert (sentence in details(page)) == has_sentence
    assert ('command' in details(page)) == has_sentence


def test_command_is_not_named_if_it_will_not_run(page_with):
    page = page_with('sh backup.sh')
    page.opts.without_downloading_files = True
    page._show_preview()
    without_downloading = details(page)
    page.opts.without_downloading_files = False

    page._always_skip_entries(range(page._preview_model.rowCount()))

    assert 'command' not in without_downloading + details(page)


def test_slow_command_is_shown_until_it_has_run(page_with, command, qtbot, announced):
    page = page_with(command.entry)

    download_until_the_command_is_shown(qtbot, page)
    headline, buttons_while_it_runs = page.panel.headline.text(), buttons(page)
    focus_while_it_runs = page.window().focusWidget()
    qtbot.keyClick(page, Qt.Key.Key_F5)
    shot(page.window(), 'command-running')
    command.let_it_end()
    wait_for_the_end(qtbot, page)

    running = (
        'The command save-history.py from config.json is still running. This can take some minutes. If you close'
        ' Moodle-DL, it ends too.'
    )
    assert headline == page.panel.headline.text() == 'All files are downloaded'
    assert buttons_while_it_runs == {'Stop command'}
    assert focus_while_it_runs is page.panel
    assert details(page).endswith('The command save-history.py has run.')
    assert 'geheim' not in ' '.join(announced)
    assert announced.count(running) == announced.count('The command save-history.py has run.') == 1
    assert buttons(page) == {'Scan again'}
    assert page.window().focusWidget() is page.scan_btn
    assert page.command_message.isHidden()


def test_fast_command_is_only_named_after_it_has_run(page_with, command, qtbot, announced):
    command.let_it_end()
    page = page_with(command.entry)
    page._command._timer.setInterval(WAIT_MS)

    page.start_btn.click()
    wait_for_the_end(qtbot, page)

    assert details(page).endswith('The command save-history.py has run.')
    assert not any('command' in text for text in announced if text.startswith(('All files', 'The command')))


def test_stop_ends_only_the_command(page_with, command, qtbot, channel):
    page = page_with(command.entry, telegram={'token': '1:fake', 'chat_id': '42', 'send_error_msg': True})
    download_until_the_command_is_shown(qtbot, page)
    sent_before = len(channel)
    page.stop_command_btn.setFocus()

    page.stop_command_btn.click()
    after_the_click = (page.stop_command_btn.text(), page.stop_command_btn.isEnabled(), page.window().focusWidget())
    wait_for_the_end(qtbot, page)

    assert after_the_click == ('Stopping...', False, page.panel)
    assert page.panel.headline.text() == 'All files are downloaded'
    assert details(page).endswith('You stopped the command save-history.py. It runs again after the next download.')
    assert page.command_message.isHidden()
    assert len(channel) == sent_before == 1
    assert page.window().focusWidget() is page.scan_btn
    assert page.stop_command_btn.text() == 'Stop command'


def test_expired_login_is_told_before_the_command(page_with, command, qtbot, channel, fake_moodle):
    page = page_with(
        command.entry,
        telegram={'token': '1:fake', 'chat_id': '42', 'send_error_msg': True},
        # The other file has to arrive before.
        max_parallel_downloads=1,
    )
    fake_moodle.expires_before = 'sheet.pdf'

    download_until_the_command_is_shown(qtbot, page)
    told_while_it_runs = [message for message in channel if 'log in again' in message]
    command.let_it_end()
    wait_for_the_end(qtbot, page)

    assert len(told_while_it_runs) == 1


def test_command_shown_by_hand_is_not_shown_again(qtbot):
    state = CommandState(None)
    state._timer.setInterval(1)
    shown = []
    state.got_slow.connect(lambda: shown.append(True))

    state.start('save-history.sh')
    state._show_as_running()

    assert not state._timer.isActive()
    assert shown == [True]


def test_failed_command_has_a_message_and_a_notification(page_with, command, qtbot, channel, announced):
    command.write("print('<b>fatal</b> https://me:hunter2secret@git.example/x'); sys.exit(3)")
    command.let_it_end()
    page = page_with(command.entry, telegram={'token': '1:fake', 'chat_id': '42', 'send_error_msg': True})

    page.start_btn.click()
    wait_for_the_end(qtbot, page)
    shot(page.window(), 'command-failed')

    text = page.command_message.text()
    assert text.split('\n')[:2] == [
        'Your files are saved, but the command save-history.py from config.json did not work. It ended with error 3.'
        ' Check the script or the command. It runs again after the next download.',
        'Last line of its output: <b>fatal</b> https://[censored]@git.example/x',
    ]
    assert announced.count(text) == 1
    assert page.panel.headline.text() == 'All files are downloaded'
    assert 'command' not in details(page)
    assert page.scan_btn.property('kind') != 'primary'
    assert len(channel) == 2
    assert 'save-history.py' in channel[1]
    assert 'fatal' not in channel[1]
    assert 'geheim' not in channel[1] + text

    page.scan_btn.click()
    assert page.command_message.isHidden()


@pytest.mark.parametrize(
    ('entry', 'text'),
    [
        ('no-such-program-for-moodle-dl x', 'The program was not found on this computer.'),
        ('sh "', 'The entry post_sync_command in config.json is not written correctly.'),
    ],
)
def test_command_that_can_not_run_is_told_after_the_download(page_with, qtbot, entry, text):
    page = page_with(entry)

    page.start_btn.click()
    wait_for_the_end(qtbot, page)

    assert text.lower() in page.command_message.text().lower()


def test_hanging_command_is_told(page_with, command, qtbot, monkeypatch):
    page = page_with(command.entry)
    monkeypatch.setattr(post_sync_command, '_LIMIT_SECONDS', 0)

    page.start_btn.click()
    wait_for_the_end(qtbot, page)

    assert 'It was ended after one hour' in page.command_message.text()
    assert 'If it needs longer, start it once yourself.' in page.command_message.text()


def test_new_scan_waits_for_the_command_and_leaves_its_failure_there(page_with, command, qtbot):
    command.write('sys.exit(3)')
    page = page_with(command.entry)
    download_until_the_command_is_shown(qtbot, page)

    page.scan_after_login()
    shot(page.window(), 'command-waiting')
    waiting = (page.panel.headline.text(), details(page), buttons(page))
    command.let_it_end()
    qtbot.waitUntil(lambda: page._phase is Phase.PREVIEW, timeout=WAIT_MS)

    assert waiting == (
        'The last run is still ending...',
        'The command save-history.py from config.json is still running. The scan starts by itself after that.',
        {'Stop command', 'Stop waiting'},
    )
    assert page.panel.headline.text() == 'No new files'
    assert 'It ended with error 3.' in page.command_message.text()


def test_stop_waiting_does_not_end_the_command(page_with, command, qtbot):
    page = page_with(command.entry)
    download_until_the_command_is_shown(qtbot, page)
    page.scan_after_login()
    page._time_since_scan_start.invalidate()

    page.stop_waiting_btn.click()

    assert page._phase is Phase.STOPPED
    assert page._workers.is_running
    command.let_it_end()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    assert page.command_message.isHidden()


@pytest.fixture
def overdue_page(page_with, command, qtbot, monkeypatch):
    "A scan without new files has started the command, because an earlier run could not send its news."
    fail = True

    def deliver(_self, _items):
        if fail:
            raise ConnectionError('no network')

    monkeypatch.setattr(TelegramService, 'deliver', deliver)
    page = page_with('', telegram={'token': '1:fake', 'chat_id': '42'})
    page.start_btn.click()
    wait_for_the_end(qtbot, page)
    fail = False
    page.config.set_property('post_sync_command', command.entry)
    page.scan_btn.click()
    wait_until_it_is_shown(qtbot, page)
    return page


def test_command_for_the_news_of_an_earlier_run(overdue_page, command, qtbot):
    page = overdue_page
    while_it_runs = (page.panel.headline.text(), buttons(page), page.full_scan_btn.isHidden())

    command.let_it_end()
    qtbot.waitUntil(lambda: 'has run' in details(page), timeout=WAIT_MS)

    assert while_it_runs == ('No new files', {'Stop command'}, True)
    assert buttons(page) == {'Scan again'}


def test_download_waits_for_the_command_of_the_scan(overdue_page, command, qtbot):
    page = overdue_page

    page._wait_for_the_own_worker()
    waiting = (details(page), buttons(page))
    page.stop_waiting_btn.click()
    is_running_after_the_wait = page._workers.is_running
    command.let_it_end()
    qtbot.waitUntil(lambda: 'has run' in details(page), timeout=WAIT_MS)

    assert waiting == (
        'The command save-history.py from config.json is still running. The download starts by itself after that.',
        {'Stop command', 'Stop waiting'},
    )
    assert is_running_after_the_wait


def test_closing_the_window_ends_the_command(page_with, command, qtbot):
    page = page_with(command.entry)
    page.start_btn.click()
    qtbot.waitUntil(command.has_started, timeout=WAIT_MS)
    worker = page._download_worker

    page.window().close()

    assert worker.wait(WAIT_MS)


def test_command_that_the_end_of_the_window_prevents_is_in_the_log(page_with, command, qtbot, monkeypatch, caplog):
    caplog.set_level('INFO')
    page = page_with(command.entry)
    send_news = workers.send_news

    def send_and_close(*arguments):
        changes = send_news(*arguments)
        page._download_worker.leave()
        return changes

    monkeypatch.setattr(workers, 'send_news', send_and_close)

    page.start_btn.click()
    wait_for_the_end(qtbot, page)

    assert not command.has_started()
    assert 'The command save-history.py was stopped' in caplog.text


def test_settings_show_the_command_without_its_arguments(window_with_courses, command, qtbot):
    settings = window_with_courses.settings_page
    part = settings.command_settings

    window_with_courses.act_settings.trigger()
    without = part.isHidden()
    texts = []
    for entry in (command.entry, 'sh "'):
        settings.config.set_property('post_sync_command', entry)
        window_with_courses.act_download.trigger()
        window_with_courses.act_settings.trigger()
        texts.append(
            (part.explanation.text() if not part.explanation.isHidden() else '', part.wrong_entry_message.text())
        )
        settings._scroll.verticalScrollBar().setValue(10**6)
        shot(window_with_courses, f'settings-command-{len(texts)}')
    (explanation, no_problem), (no_explanation, problem) = texts

    assert without
    assert 'starts save-history.py on this computer' in explanation
    assert 'geheim' not in explanation
    assert (no_problem, no_explanation) == ('', '')
    assert 'post_sync_command in config.json is not written correctly' in problem
    assert not settings.has_unsaved_changes()
