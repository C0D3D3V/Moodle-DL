"""Files at a server without encryption: the way to the support, and the question before the server is allowed."""

import json

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QPushButton  # noqa: E402

from moodle_dl.config_file import ConfigFile  # noqa: E402
from moodle_dl.downloader.task import Task  # noqa: E402
from moodle_dl.failures import ExpiredLoginError  # noqa: E402
from moodle_dl.gui.dialogs import confirm as confirm_module  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.pages import download_page as download_page_module  # noqa: E402
from moodle_dl.gui.widgets import message as message_module  # noqa: E402
from moodle_dl.gui.widgets import unencrypted_message as unencrypted_message_module  # noqa: E402
from moodle_dl.gui.widgets.page_scroll import page_scroll_around  # noqa: E402
from moodle_dl.moodle.login_guard import FileElsewhereError, UnencryptedFileError  # noqa: E402
from tests.conftest import make_opts, write_config  # noqa: E402
from tests.core.test_login_guard import CONTENT, HTTPS, list_a_file  # noqa: E402
from tests.fake_moodle import TOKEN  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot, wait_for_the_end_of_the_download  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, pages_that_scroll_sideways  # noqa: E402
from tests.moved_moodle import many_names  # noqa: E402

pytestmark = pytest.mark.gui

KEY = 'send_token_unencrypted_to'
TOKEN_OF_A_MOODLE = '0123456789abcdef' * 2
SERVER = 'files.uni.example'


def refused(server: str = SERVER) -> UnencryptedFileError:
    return UnencryptedFileError(server, is_led=False, server_to_allow=server)


def saved_servers(workdir):
    return json.loads((workdir / 'config.json').read_text(encoding='utf-8')).get(KEY)


@pytest.fixture
def fail_with(window_with_courses, qtbot, monkeypatch):
    "Downloads the two files, and each fails with its error."
    page = window_with_courses.download_page
    monkeypatch.setattr(download_page_module, 'tell', lambda *_args, **_: None)

    def fail_with(*errors):
        waiting = list(errors)

        async def fail(task):
            task.status.error = waiting.pop()
            task.report_failure()

        monkeypatch.setattr(Task, 'real_run', fail)
        page.start_btn.click()
        wait_for_the_end_of_the_download(qtbot, page)
        qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
        return page

    return fail_with


@pytest.fixture
def answer(monkeypatch):
    "@return: A function that sets the button to press in the question. It returns the questions."
    questions = []

    def set_answer(name_or_key):
        def exec_dialog(dialog):
            dialog.show()
            let_qt_finish()
            questions.append(dialog.accessibleDescription())
            shot(dialog, 'question-unencrypted-server')
            if isinstance(name_or_key, str):
                dialog.findChild(QPushButton, name_or_key).click()
            else:
                from PySide6.QtTest import QTest

                QTest.keyClick(dialog.focusWidget(), name_or_key)
            let_qt_finish()
            return dialog.result()

        monkeypatch.setattr(confirm_module._MessageDialog, 'exec', exec_dialog)
        return questions

    return set_answer


@pytest.mark.parametrize(
    ('errors', 'text', 'button'),
    [
        (
            [refused(), FileElsewhereError('x.example')],
            '1 file is at files.uni.example, a server without encryption. To load it, Moodle-DL would have to send the'
            ' key to your account there, and others in the same network could read it.',
            'Allow this server...',
        ),
        (
            [refused(), refused()],
            '2 files are at files.uni.example, a server without encryption. To load them, Moodle-DL would have to send'
            ' the key to your account there, and others in the same network could read it.',
            'Allow this server...',
        ),
        (
            [refused('b.example:8080'), refused('a.example')],
            '2 files are at servers without encryption: a.example, b.example:8080. To load them, Moodle-DL would have'
            ' to send the key to your account there, and others in the same network could read it.',
            'Allow these servers...',
        ),
    ],
    ids=['one file', 'two files', 'two servers'],
)
def test_the_message_names_the_servers(fail_with, monkeypatch, errors, text, button):
    announced = []
    for module in (download_page_module, message_module):
        monkeypatch.setattr(module, 'announce', lambda _widget, text: announced.append(text))
    page = fail_with(*errors)
    message = page.unencrypted_message
    shot(page.window(), 'download-unencrypted')

    assert message.isVisible()
    assert (message.text(), message.accessibleName(), message.level) == (text, text, 'warning')
    assert (message.support_btn.text(), message.allow_btn.text()) == ('Copy a text for the support', button)
    assert announced.count(text) == 1
    assert announced[-1] == text
    assert announced[-2].startswith('Finished, 2 of 2 files not downloaded')


@pytest.mark.parametrize(
    'errors',
    [
        [UnencryptedFileError(SERVER, is_led=True)] * 2,
        # A file that needs the cookies
        [UnencryptedFileError(SERVER, is_led=False)] * 2,
        [FileElsewhereError(SERVER), TimeoutError()],
    ],
    ids=['redirect', 'cookies', 'others'],
)
def test_nothing_is_offered_that_would_not_help(fail_with, errors):
    assert fail_with(*errors).unencrypted_message.isHidden()


def test_nothing_is_offered_after_a_cancel_or_with_an_expired_login(fail_with):
    page = fail_with(refused(), refused())
    message = page.unencrypted_message
    message.clear()

    page._is_cancelled = True
    page._on_notify_done()
    is_hidden_after_a_cancel = message.isHidden()
    page._is_cancelled = False
    page.login_needed_message.show_after_a_download(ExpiredLoginError())
    page._on_notify_done()

    assert is_hidden_after_a_cancel
    assert message.isHidden()


def test_a_log_out_takes_the_message_away(fail_with):
    page = fail_with(refused(), refused())

    page.log_out()

    assert page.unencrypted_message.isHidden()


def test_the_text_for_the_support_has_no_secret(fail_with, monkeypatch, fake_moodle):
    announced = []
    page = fail_with(refused(), refused('b.example:8080'))
    monkeypatch.setattr(unencrypted_message_module, 'announce', lambda _widget, text: announced.append(text))
    monkeypatch.setattr(message_module, 'announce', lambda _widget, text: announced.append(text))
    message = page.unencrypted_message
    before = message.text()

    message.support_btn.click()
    message.support_btn.click()

    copied = 'Copied. Send it to the support of your university.'
    assert announced == [copied, copied]
    assert message.text() == f'{before}\n\n{copied}'
    assert message.support_btn.isEnabled()
    text = QGuiApplication.clipboard().text()
    assert text.startswith(f'Hello, our Moodle ({fake_moodle.base_url}) lists files')
    assert 'http://b.example:8080, http://files.uni.example.' in text
    assert '$CFG->wwwroot' in text
    assert TOKEN not in text
    assert 'pluginfile' not in text


def test_many_servers_leave_the_buttons_on_the_screen(german, fail_with, answer, monkeypatch):
    page = fail_with(refused(), refused())
    message = page.unencrypted_message
    servers = sorted(f'files-{number:03}.uni.example' for number in range(200))
    questions = answer('keep')
    dialogs = []

    def remember(dialog):
        dialogs.append((dialog.height(), dialog.details.toPlainText().splitlines()))
        dialog.done(0)

    monkeypatch.setattr(confirm_module._MessageDialog, 'reject', remember)
    message.offer(servers, 'https://moodle.uni.example')
    shot(page.window(), 'download-many-unencrypted')
    message.allow_btn.click()

    [(height, named)] = dialogs
    assert named == servers
    assert height <= page.window().height()
    for text in (questions[0], message.text()):
        assert 'files-002.uni.example und 197 weiteren' in text
        assert 'files-003' not in text
    assert 'bis du die Server in den Einstellungen entfernst' in questions[0]
    assert 'Sie könnten auch die Dateien austauschen.' in questions[0]


def test_allowing_saves_the_server_and_scans_once(fail_with, answer, workdir, qtbot, monkeypatch):
    page = fail_with(refused(), refused())
    page.config.set_property(KEY, ['old.example'])
    scans = []
    scan = page._scan
    monkeypatch.setattr(page, '_scan', lambda is_full: scans.append(is_full) or scan(is_full))
    questions = answer('do_it')
    before = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    page.unencrypted_message.allow_btn.setFocus()

    page.unencrypted_message.allow_btn.click()
    focus = page.window().focusWidget()
    qtbot.waitUntil(lambda: page.start_btn.isEnabled() and not page._workers.is_running, timeout=WAIT_MS)

    assert len(questions) == 1
    assert SERVER in questions[0]
    assert json.loads((workdir / 'config.json').read_text(encoding='utf-8')) == before | {KEY: ['old.example', SERVER]}
    assert scans == [False]
    assert focus is page.panel
    assert page.unencrypted_message.isHidden()


def test_the_question_names_what_a_damaged_list_allows_again(fail_with, answer, workdir, monkeypatch):
    page = fail_with(refused(), refused())
    page.config.set_property(KEY, ['good.example', 'a b'])
    monkeypatch.setattr(page, '_scan', lambda _is_full: None)
    questions = answer('do_it')

    page.unencrypted_message.allow_btn.click()

    assert 'loads the files from files.uni.example, good.example. Others' in questions[0]
    assert sorted(saved_servers(workdir)) == [SERVER, 'good.example']


@pytest.mark.parametrize('way', ['keep', Qt.Key.Key_Escape, Qt.Key.Key_Return], ids=['button', 'Escape', 'Enter'])
def test_not_allowing_changes_nothing(fail_with, answer, workdir, monkeypatch, way):
    page = fail_with(refused(), refused())
    monkeypatch.setattr(page, '_scan', lambda _is_full: pytest.fail('no scan may start'))
    answer(way)
    page.unencrypted_message.allow_btn.setFocus()

    page.unencrypted_message.allow_btn.click()

    assert saved_servers(workdir) is None
    assert page.unencrypted_message.isVisible()
    assert page.window().focusWidget() is page.unencrypted_message.allow_btn


def test_a_permission_that_can_not_be_saved_starts_no_scan(fail_with, answer, workdir, monkeypatch):
    page = fail_with(refused(), refused())
    monkeypatch.setattr(page, '_scan', lambda _is_full: pytest.fail('no scan may start'))

    def fail(*_):
        raise OSError('No space left')

    monkeypatch.setattr(ConfigFile, 'replace', fail)
    answer('do_it')

    page.unencrypted_message.allow_btn.click()

    message = page.unencrypted_message
    assert message.level == 'error'
    assert 'No space left' in message.text()
    assert message.support_btn.isVisible()
    assert message.allow_btn.isVisible()
    assert saved_servers(workdir) is None
    assert page.config.get_servers_allowed_without_encryption() == []


def test_the_keyboard_leads_through_the_message_to_the_list(fail_with, qtbot):
    page = fail_with(refused(), refused())
    page.scan_btn.setFocus()
    order = []
    for _ in range(3):
        qtbot.keyClick(page.window().focusWidget(), Qt.Key.Key_Tab)
        order.append(page.window().focusWidget())

    assert order == [page.unencrypted_message.support_btn, page.unencrypted_message.allow_btn, page.table_view]


@pytest.mark.parametrize('place', ['download', 'settings'])
def test_nothing_is_cut_off_in_german_with_a_large_font(german, large_font, fail_with, answer, place):
    page = fail_with(refused(), refused())
    if place == 'settings':
        page.config.set_property(KEY, ['a b'])
    else:
        answer('keep')
        page.unencrypted_message.allow_btn.click()
    window, widget = page.window(), page.unencrypted_message
    if place == 'settings':
        window.act_settings.trigger()
        widget = window.settings_page.damaged_servers_message
    let_qt_finish()
    page_scroll_around(widget).ensureWidgetVisible(widget)
    let_qt_finish()
    shot(window, 'unencrypted-large')

    assert cut_off_texts(window) == []
    assert pages_that_scroll_sideways(window) == []


def test_after_the_permission_the_files_arrive(qtbot, workdir, monkeypatch, answer):
    "The whole way, with a Moodle that has https."
    monkeypatch.setattr(download_page_module, 'tell', lambda *_args, **_: None)
    with many_names(monkeypatch) as names:
        other = names.address('http://files.uni.example:{http_port}')
        write_config(workdir, list_a_file(names, names.address(HTTPS), other), use_http=False, skip_cert_verify=True)
        window = MainWindow(make_opts(workdir))
        qtbot.addWidget(window)
        window.show()
        page = window.download_page

        def download():
            qtbot.waitUntil(lambda: page.start_btn.isEnabled() and not page._workers.is_running, timeout=WAIT_MS)
            page.start_btn.click()
            wait_for_the_end_of_the_download(qtbot, page)
            qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

        download()
        received_before = names.received_at(other)
        answer('do_it')
        page.unencrypted_message.allow_btn.click()
        download()

        assert received_before == []
        assert saved_servers(workdir) == [other.partition('://')[2]]
        assert [path.read_bytes() for path in workdir.rglob('*.pdf')] == [CONTENT]
        assert page.unencrypted_message.isHidden()


@pytest.mark.parametrize('number_of_servers', [1, 5])
def test_the_question_has_its_buttons_on_a_low_screen(
    german, large_font, fail_with, answer, monkeypatch, qtbot, number_of_servers
):
    page = fail_with(refused(), refused())
    monkeypatch.setattr(confirm_module, '_usable_height', lambda _: 600)
    questions = answer('keep')
    looks = []

    def look(dialog):
        end = dialog.scroll.verticalScrollBar()
        keep = dialog.findChild(QPushButton, 'keep')
        in_sight = all(
            button.visibleRegion().boundingRect() == button.rect() for button in dialog.findChildren(QPushButton)
        )
        qtbot.keyClick(keep, Qt.Key.Key_End)
        looks.append((dialog.height() <= 600, in_sight, keep.isDefault(), end.value() == end.maximum()))
        dialog.done(0)

    monkeypatch.setattr(confirm_module._MessageDialog, 'reject', look)
    page.unencrypted_message.offer([f'files-{n}.uni.example' for n in range(number_of_servers)], 'https://m.example')
    page.unencrypted_message.allow_btn.click()

    assert looks == [(True, True, True, True)]
    assert questions[0].endswith('Andere Server bleiben gesperrt.')


# --- The page Settings ---


@pytest.fixture
def settings(window_with_courses, root_log_level):
    window_with_courses.act_settings.trigger()
    return window_with_courses.settings_page


def test_a_pasted_address_becomes_a_server(settings, workdir):
    field = settings.unencrypted_servers_input
    has_changes_before = settings.has_unsaved_changes()

    field.setPlainText('http://Files.Uni.Example/x/y.pdf?token=1\n\n  b.example:8080 \nfiles.uni.example\n')
    has_changes = settings.has_unsaved_changes()
    settings.save_btn.click()

    assert (has_changes_before, has_changes, settings.has_unsaved_changes()) == (False, True, False)
    assert saved_servers(workdir) == [SERVER, 'b.example:8080']
    assert field.toPlainText() == f'{SERVER}\nb.example:8080'
    assert settings.save_bar.message.text() == 'Settings saved.'
    page_scroll_around(field).ensureWidgetVisible(field)
    shot(settings.window(), 'settings-unencrypted-servers')

    field.clear()
    settings.save_btn.click()

    assert saved_servers(workdir) == []


@pytest.mark.parametrize(
    ('line', 'text'),
    [
        (
            f'https://b.example/x?token={TOKEN}',
            '"https://b.example/x?..." begins with https and needs no permission. For files without encryption, write'
            ' only the server, like files.uni.example.',
        ),
        ('a b', '"a b" is not a server. Write it like files.uni.example, one per line.'),
        (
            'student:ge@heim@files.uni.example',
            '"...@files.uni.example" is not a server. Write it like files.uni.example, one per line.',
        ),
        (
            'http://student:ge@heim@files.uni.example/x?key=1',
            '"http://...@files.uni.example/x?..." is not a server. Write it like files.uni.example, one per line.',
        ),
        (
            'https://student:geheim@b.example',
            '"https://...@b.example" is not a server. Write it like files.uni.example, one per line.',
        ),
        (TOKEN_OF_A_MOODLE, '"..." is not a server. Write it like files.uni.example, one per line.'),
        ('Private8' * 8, '"..." is not a server. Write it like files.uni.example, one per line.'),
        ('https://b.example:99999', 'This line is not a server. Write it like files.uni.example, one per line.'),
        ('http://u:geheim@[::1', 'This line is not a server. Write it like files.uni.example, one per line.'),
        (f'{TOKEN_OF_A_MOODLE} x', '"... x" is not a server. Write it like files.uni.example, one per line.'),
        (
            f'{"a" * 65}.example:8080',
            f'"{"a" * 65}.example:8080" is not a server. Write it like files.uni.example, one per line.',
        ),
    ],
    ids=[
        'https',
        'space',
        'password',
        'http and password',
        'https and password',
        'token',
        'private token',
        'unreadable',
        'unreadable with password',
        'token and more',
        'too long',
    ],
)
def test_a_line_that_is_no_server_saves_nothing(settings, workdir, line, text):
    before = (workdir / 'config.json').read_text(encoding='utf-8')
    settings.spin_api_calls.setValue(3)
    settings.unencrypted_servers_input.setPlainText(f'files.uni.example\n{line}\nc.example')

    settings.save_btn.click()
    let_qt_finish()
    shot(settings.window(), 'settings-wrong-unencrypted-server')

    message = settings.save_bar.message
    assert (workdir / 'config.json').read_text(encoding='utf-8') == before
    assert message.level == 'error'
    assert message.text() == text
    assert settings.unencrypted_servers_input.textCursor().block().text() == line
    assert settings.window().focusWidget() is settings.unencrypted_servers_input
    assert settings.has_unsaved_changes()


def test_saving_other_settings_leaves_the_servers_alone(settings, workdir):
    settings.config.set_property(KEY, ['Files.Uni.Example'])
    settings.on_show()
    settings.spin_api_calls.setValue(3)

    settings.save_btn.click()

    assert saved_servers(workdir) == ['Files.Uni.Example']


@pytest.mark.parametrize('servers', [[], [SERVER]], ids=['none', 'one'])
def test_saving_the_field_replaces_a_damaged_list(settings, workdir, servers):
    settings.config.set_property(KEY, ['Files.Uni.Example', 5])
    settings.on_show()

    field, message = settings.unencrypted_servers_input, settings.damaged_servers_message
    assert field.toPlainText() == ''
    assert message.isVisible()
    assert message.text().startswith('The saved list is damaged, so no server is allowed.')
    assert field.accessibleDescription().endswith(message.text())
    page_scroll_around(message).ensureWidgetVisible(message)
    shot(settings.window(), 'settings-damaged-unencrypted-servers')

    field.setPlainText('\n'.join(servers))
    settings.save_btn.click()

    assert saved_servers(workdir) == servers
    assert message.isHidden()
    assert field.accessibleDescription().endswith('Empty means none.')


TO_ALLOW_AGAIN = 'To allow a server again, write it under "Servers without encryption" and save.'
REMOVED = (
    'Settings saved. The damaged list of servers without encryption was removed, so no server is allowed any more.'
)


@pytest.mark.parametrize(
    ('damaged_list', 'field', 'warning_ends', 'saved_text'),
    [
        (
            ['good.example', 'other.example:8080', f'student:geheim@{TOKEN_OF_A_MOODLE}/secret'],
            '',
            'It has: good.example, other.example:8080.',
            f'{REMOVED} It also had: good.example, other.example:8080. {TO_ALLOW_AGAIN}',
        ),
        ('good.example', '', 'It has: good.example.', f'{REMOVED} It also had: good.example. {TO_ALLOW_AGAIN}'),
        (['a b'], '', 'Saving the empty field removes the list.', f'{REMOVED} {TO_ALLOW_AGAIN}'),
        (
            ['good.example', SERVER, 'a b'],
            SERVER,
            f'It has: good.example, {SERVER}.',
            'Settings saved. The damaged list of servers without encryption was replaced. It also had: good.example.'
            f' {TO_ALLOW_AGAIN}',
        ),
        (['good.example', 'a b'], 'good.example', 'It has: good.example.', 'Settings saved.'),
    ],
    ids=['another setting', 'a text', 'nothing readable', 'one left out', 'all again'],
)
def test_no_server_of_a_damaged_list_is_lost_without_a_word(settings, damaged_list, field, warning_ends, saved_text):
    settings.config.set_property(KEY, damaged_list)
    settings.on_show()
    settings.spin_api_calls.setValue(3)
    warning = settings.damaged_servers_message.text()
    settings.unencrypted_servers_input.setPlainText(field)

    settings.save_btn.click()

    assert warning.endswith(warning_ends)
    assert settings.save_bar.message.text() == saved_text


def test_the_question_before_leaving_says_that_a_damaged_list_goes_away(settings):
    settings.config.set_property(KEY, ['good.example', 'a b'])
    settings.on_show()
    before = settings.describe_unsaved_changes(False)
    settings.unencrypted_servers_input.setPlainText(SERVER)

    assert before.endswith('Saving also removes the damaged list of servers without encryption. It has: good.example.')
    assert 'damaged' not in settings.describe_unsaved_changes(False)


def test_the_lost_servers_are_whole_in_sight_in_german_with_a_large_font(german, large_font, settings):
    settings.config.set_property(KEY, ['good.example', 'other.example:8080', 'a b'])
    settings.on_show()
    let_qt_finish()
    warning = settings.damaged_servers_message
    page_scroll_around(warning).ensureWidgetVisible(warning)
    let_qt_finish()
    shot(settings.window(), 'settings-damaged-list-large')

    settings.save_btn.click()
    let_qt_finish()
    message = settings.save_bar.message
    shot(settings.window(), 'settings-damaged-list-removed-large')

    assert 'Darin standen auch: good.example, other.example:8080.' in message.text()
    assert message.visibleRegion().boundingRect() == message.rect()
    assert cut_off_texts(settings.window()) == []
    assert pages_that_scroll_sideways(settings.window()) == []


def test_a_flag_is_named_but_not_saved(window_with_courses, root_log_level, workdir):
    page = window_with_courses.settings_page
    page.opts.send_token_unencrypted_to = [SERVER]
    window_with_courses.act_settings.trigger()

    page.save_btn.click()

    assert page.flags_label.text().endswith(f': --send-token-unencrypted-to {SERVER}')
    assert page.unencrypted_servers_input.toPlainText() == ''
    assert saved_servers(workdir) is None
