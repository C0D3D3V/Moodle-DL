"""Whoever leaves a page with unsaved changes, or closes the window, is asked once: stay, do not save, or save."""

import json

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import SIGNAL, QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from moodle_dl.failures import ExpiredLoginError  # noqa: E402
from moodle_dl.gui import main_window as main_window_module  # noqa: E402
from moodle_dl.gui.desktop_window import DesktopWindow  # noqa: E402
from moodle_dl.gui.dialogs import confirm  # noqa: E402
from moodle_dl.gui.folder_memory import FolderMemory  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.one_window import WindowOfAFolder  # noqa: E402
from tests.conftest import make_opts, write_config  # noqa: E402
from tests.fake_moodle import section  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, pages_that_scroll_sideways  # noqa: E402
from tests.gui.test_desktop_window import options_without_a_folder  # noqa: E402

pytestmark = pytest.mark.gui

STAY, LOSE, SAVE = 'keep', 'do_not_save', 'save'
TELEGRAM = {'token': '1:fake', 'chat_id': '42', 'send_error_msg': True}


def text_for(name: str) -> str:
    return f'Not saved yet: {name}. Without saving, your changes are lost.'


@pytest.fixture
def answers(monkeypatch, request):
    "The buttons that the user presses, one for each question. Collects what the questions say."
    pending, questions = [], []

    def press(dialog):
        dialog.show()
        let_qt_finish()
        buttons = [button.text() for button in dialog.findChildren(confirm.QWidget) if hasattr(button, 'setDefault')]
        questions.append((dialog.accessibleName(), dialog.accessibleDescription(), buttons))
        assert dialog.focusWidget().objectName() == STAY
        assert cut_off_texts(dialog) == []
        shot(dialog, f'unsaved-question-{len(questions)}-{request.function.__name__}')
        dialog.findChild(confirm.QWidget, pending.pop(0)).click()
        return dialog.result()

    monkeypatch.setattr(confirm._MessageDialog, 'exec', press)
    pending_and_questions = pending, questions
    yield pending_and_questions
    assert pending == []


@pytest.fixture
def window(window_with_courses, qtbot):
    with qtbot.waitActive(window_with_courses, timeout=WAIT_MS):
        window_with_courses.activateWindow()
    return window_with_courses


def saved(workdir) -> dict:
    return json.loads((workdir / 'config.json').read_text(encoding='utf-8'))


def open_courses(window, qtbot):
    window.act_config.trigger()
    page = window.config_page
    qtbot.waitUntil(lambda: bool(page._course_checkboxes) and not page._workers.is_running, timeout=WAIT_MS)
    return page


def change_courses(window, qtbot):
    page = open_courses(window, qtbot)
    page._course_checkboxes[304].click()
    page.opt_books.click()
    return page


def change_settings(window, _qtbot):
    window.act_settings.trigger()
    window.settings_page.spin_downloads.setValue(3)
    return window.settings_page


def change_the_weekly_look(window, _qtbot):
    window.act_settings.trigger()
    window.settings_page.updates_section.weekly_look.click()
    return window.settings_page


def change_a_channel(window, _qtbot):
    window.act_notifications.trigger()
    telegram = window.notifications_page.telegram
    telegram.token_input.setText('1:fake')
    telegram.chat_id_input.setText('42')
    return window.notifications_page


def change_the_length(window, _qtbot):
    window.act_notifications.trigger()
    page = window.notifications_page
    page.tabs.setCurrentIndex(5)
    page.length.complete_texts.click()
    return page


CHANGES = {
    'Courses': change_courses,
    'Settings': change_settings,
    'weekly look': change_the_weekly_look,
    'Telegram': change_a_channel,
    'Length of messages': change_the_length,
}


@pytest.fixture(params=CHANGES)
def changed(request, window, qtbot):
    "@return: The name of the place, and the open page with a change"
    return request.param, CHANGES[request.param](window, qtbot)


def entry_of_the_open_page(window) -> str:
    [entry] = [
        entry.objectName() for entry in window.navigation._entries.values() if entry.property('kind') == 'current'
    ]
    return entry


def test_who_stays_finds_everything_as_before(window, changed, answers, workdir):
    name, page = changed
    pending, questions = answers
    before = saved(workdir)
    index, entry, focused = window.stack.currentIndex(), entry_of_the_open_page(window), window.focusWidget()

    pending.append(STAY)
    window.act_download.trigger()

    title, text, buttons = questions[0]
    assert title == 'Save your changes?'
    assert text.startswith(f'Not saved yet: {"Settings" if name == "weekly look" else name}. Without saving, your')
    assert buttons == ['Stay here', 'Do not save', 'Save']
    assert (window.stack.currentIndex(), entry_of_the_open_page(window), window.focusWidget()) == (
        index,
        entry,
        focused,
    )
    assert page.has_unsaved_changes()
    assert saved(workdir) == before


def test_who_does_not_save_finds_what_is_saved(window, changed, answers, workdir, qtbot):
    _, page = changed
    pending, _ = answers
    before, index = saved(workdir), window.stack.currentIndex()

    pending.append(LOSE)
    window.act_download.trigger()
    page_after_the_question = window.stack.currentIndex()
    has_changes = page.has_unsaved_changes()
    window._page_actions[index].trigger()

    assert page_after_the_question == window.PAGE_DOWNLOAD
    assert not has_changes
    assert not page.has_unsaved_changes()
    assert saved(workdir) == before
    assert not window.config_page.opt_books.isChecked()
    assert window.settings_page.spin_downloads.value() != 3
    assert window.notifications_page.telegram.token_input.text() == ''


def test_who_saves_goes_on_without_another_question(window, changed, answers, workdir):
    name, page = changed
    pending, _ = answers

    pending.append(SAVE)
    window.act_download.trigger()

    options = saved(workdir)
    assert window.stack.currentIndex() == window.PAGE_DOWNLOAD
    assert not page.has_unsaved_changes()
    if name == 'Courses':
        assert (options['dont_download_course_ids'], options['download_books']) == ([304], True)
    elif name == 'Settings':
        assert options['max_parallel_downloads'] == 3
    elif name == 'Telegram':
        assert options['telegram'] == TELEGRAM
    elif name == 'Length of messages':
        assert options['complete_texts_in_notifications'] is True
    else:
        assert window.updates.is_weekly_look_wanted == page.updates_section.weekly_look.isChecked()


def test_a_change_that_was_taken_back_or_saved_is_no_change(window, changed, answers, qtbot):
    _, page = changed
    page.save_btn.click()
    let_qt_finish()
    window.act_download.trigger()
    courses = change_courses(window, qtbot)
    courses._course_checkboxes[304].click()
    courses.opt_books.click()

    window.act_settings.trigger()

    assert window.stack.currentIndex() == window.PAGE_SETTINGS
    assert answers[1] == []


def test_an_emptied_number_is_no_change(window, answers):
    window.act_settings.trigger()
    field = window.settings_page.spin_downloads
    field.lineEdit().clear()

    window.act_download.trigger()

    assert window.stack.currentIndex() == window.PAGE_DOWNLOAD
    assert answers[1] == []


def test_a_search_and_another_tab_are_no_changes(window, answers, qtbot):
    page = open_courses(window, qtbot)
    page.course_filter_input.setText('Alg')
    page.tabs.setCurrentWidget(page.options_tab)

    window.act_settings.trigger()

    assert window.stack.currentIndex() == window.PAGE_SETTINGS
    assert answers[1] == []


def test_the_entry_of_the_open_page_keeps_the_changes(window, changed, answers):
    _, page = changed
    index = window.stack.currentIndex()

    window._page_actions[index].trigger()
    if index == window.PAGE_SETTINGS:
        window.act_new_update.trigger()

    assert page.has_unsaved_changes()
    assert answers[1] == []


def test_a_click_on_the_navigation_gives_the_focus_back(window, answers, qtbot):
    page = change_settings(window, qtbot)
    page.exclude_extensions_input.setFocus()
    entry = window.navigation._entries[window.act_config]

    answers[0].append(STAY)
    qtbot.mouseClick(entry, Qt.MouseButton.LeftButton)

    assert window.focusWidget() is page.exclude_extensions_input


def test_after_the_question_the_keyboard_goes_on_with_the_scan_and_the_download(window, qtbot):
    "With the real exec(), because the window is not active yet when it returns."
    change_courses(window, qtbot).opt_books.setFocus()
    page = window.download_page

    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().findChild(QWidget, SAVE).click())
    window.act_download.trigger()
    focus_during_the_scan = window.focusWidget()
    qtbot.waitUntil(lambda: page.start_btn.isEnabled() and not page._workers.is_running, timeout=WAIT_MS)

    assert focus_during_the_scan is page.panel
    assert window.focusWidget() is page.start_btn


@pytest.fixture
def after_the_first_login(qtbot, fake_moodle, workdir):
    "Only the token is saved, and the page Courses is open like after a login."
    fake_moodle.ws['core_enrol_get_users_courses'] = []
    for course_id, name in ((303, 'Databases'), (304, 'Algebra')):
        fake_moodle.add_course(course_id, name, [section(course_id, 'Week 1', [])])
    write_config(workdir, fake_moodle)
    options = saved(workdir)
    for key in ('download_course_ids', 'dont_download_course_ids', 'course_filter_mode'):
        del options[key]
    (workdir / 'config.json').write_text(json.dumps(options), encoding='utf-8')
    window = MainWindow(make_opts(workdir))
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: not window.download_page._workers.is_running, timeout=WAIT_MS)
    window.download_page.log_out()
    window._on_login_success()
    qtbot.waitUntil(lambda: not window.config_page._workers.is_running, timeout=WAIT_MS)
    let_qt_finish()
    fake_moodle.calls.clear()
    return window


@pytest.mark.parametrize(('answer', 'scanned'), [(LOSE, {303, 304}), (SAVE, {303})])
def test_after_the_first_login_the_question_names_what_a_scan_does(
    after_the_first_login, answers, qtbot, fake_moodle, answer, scanned
):
    window = after_the_first_login
    pending, questions = answers
    window.config_page._course_checkboxes[304].click()

    pending += [STAY, answer]
    window.act_download.trigger()
    calls_before_the_answer = list(fake_moodle.calls)
    window.act_download.trigger()
    qtbot.waitUntil(lambda: window.download_page.panel.headline.text() == 'No new files', timeout=WAIT_MS)

    assert questions[0][1] == (
        'Not saved yet: Courses. Without saving, your changes are lost, and Moodle-DL scans all your courses.'
    )
    assert calls_before_the_answer == []
    asked = {int(call['courseid']) for call in fake_moodle.calls_of('core_course_get_contents')}
    assert asked == scanned


def test_after_the_first_login_nobody_is_asked_who_changed_nothing(after_the_first_login, answers, qtbot):
    after_the_first_login.act_download.trigger()

    assert after_the_first_login.stack.currentIndex() == after_the_first_login.PAGE_DOWNLOAD
    assert answers[1] == []


@pytest.fixture
def full_disk(monkeypatch):
    def fail(*_):
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr('moodle_dl.config.ConfigHelper._write', fail)


def test_a_failed_save_leaves_the_page_open_with_its_error(window, answers, qtbot, full_disk):
    page = change_courses(window, qtbot)
    scans = window.download_page._workers.is_running

    answers[0].append(SAVE)
    window.act_download.trigger()

    assert window.stack.currentIndex() == window.PAGE_CONFIG
    assert page.save_bar.message.text().startswith('This could not be saved.')
    assert window.focusWidget() is page.save_btn
    assert page.has_unsaved_changes()
    assert not scans
    assert not window.download_page._workers.is_running


def test_an_empty_field_of_a_channel_keeps_the_page_open_and_gets_the_focus(window, answers, qtbot):
    window.act_notifications.trigger()
    telegram = window.notifications_page.telegram
    telegram.token_input.setText('1:fake')

    answers[0].append(SAVE)
    window.act_download.trigger()

    assert window.stack.currentIndex() == window.PAGE_NOTIFICATIONS
    assert telegram.status.text() == 'Fill in first: Chat ID'
    assert window.focusWidget() is telegram.chat_id_input


def go_to_discord(page, qtbot, way: str) -> None:
    if way == 'arrow key':
        page.channel_list.setFocus()
        qtbot.keyClick(page.channel_list, Qt.Key.Key_Down)
    elif way == 'mouse':
        rect = page.channel_list.visualItemRect(page.channel_list.item(1))
        qtbot.mouseClick(page.channel_list.viewport(), Qt.MouseButton.LeftButton, pos=rect.topLeft() + QPoint(20, 10))
    else:
        page.channel_choice.setFocus()
        qtbot.keyClick(page.channel_choice, Qt.Key.Key_Down)


@pytest.mark.parametrize('way', ['mouse', 'arrow key', 'narrow window'])
def test_from_one_channel_to_another_there_is_one_question(request, window, answers, qtbot, workdir, way):
    if way == 'narrow window':
        # With the narrow letters of Windows, 640 pixels alone still have room for the list.
        request.getfixturevalue('large_font')
    window.resize(640 if way == 'narrow window' else 1080, 600)
    let_qt_finish()
    page = change_a_channel(window, qtbot)
    pending, questions = answers
    control = page.channel_choice if way == 'narrow window' else page.channel_list
    assert control.isVisible()
    row = control.currentIndex if way == 'narrow window' else control.currentRow

    pending.append(STAY)
    go_to_discord(page, qtbot, way)
    qtbot.waitUntil(lambda: len(questions) == 1, timeout=WAIT_MS)
    let_qt_finish()
    after_staying = page.open_panel(), row(), page.telegram.chat_id_input.text(), window.focusWidget()
    pending.append(SAVE)
    go_to_discord(page, qtbot, way)
    qtbot.waitUntil(lambda: page.open_panel() is page.discord, timeout=WAIT_MS)
    let_qt_finish()

    assert questions[0][1] == f'{text_for("Telegram")} Saving turns Telegram on.'
    assert after_staying == (page.telegram, 0, '42', control)
    assert len(questions) == 2
    assert row() == 1
    assert saved(workdir)['telegram'] == TELEGRAM


def test_loading_the_courses_again_keeps_the_unsaved_choice(window, answers, qtbot, fake_moodle, workdir):
    page = change_courses(window, qtbot)
    page.radio_whitelist.setChecked(True)
    fake_moodle.add_course(305, 'Statistics', [])

    page.fetch_btn.click()
    qtbot.waitUntil(lambda: 305 in page._course_checkboxes, timeout=WAIT_MS)
    ticks = {course_id: box.isChecked() for course_id, box in page._course_checkboxes.items()}
    is_answer_kept = page.radio_whitelist.isChecked()
    answers[0].append(LOSE)
    window.act_download.trigger()

    # What is saved downloads new courses too.
    assert ticks == {303: True, 304: False, 305: True}
    assert is_answer_kept
    assert page.radio_blacklist.isChecked()
    assert all(box.isChecked() for box in page._course_checkboxes.values())


def test_a_new_login_from_the_courses_asks_first(window, answers, qtbot, workdir):
    page = change_courses(window, qtbot)
    page._on_login_needed(ExpiredLoginError())

    answers[0].extend([STAY, SAVE])
    page.login_needed_message.new_login_btn.click()
    page_after_staying = window.stack.currentIndex()
    page.login_needed_message.new_login_btn.click()

    assert page_after_staying == window.PAGE_CONFIG
    assert window.stack.currentIndex() == window.PAGE_LOGIN
    assert saved(workdir)['dont_download_course_ids'] == [304]


@pytest.mark.parametrize(('answer', 'is_open'), [(STAY, True), (LOSE, False)])
def test_a_dialog_that_leads_to_the_download_asks_first(window, answers, qtbot, monkeypatch, answer, is_open):
    page = change_settings(window, qtbot)
    opened = []
    monkeypatch.setattr(main_window_module, 'run_dialog', opened.append)
    monkeypatch.setattr(
        main_window_module,
        'find_move',
        lambda _session: type('Move', (), {'can_wait': False})(),
    )

    answers[0].append(answer)
    window.act_old_files.trigger()

    assert opened == []
    assert (window.stack.currentIndex() == window.PAGE_SETTINGS) == is_open
    assert page.has_unsaved_changes() == is_open


def test_a_dialog_above_the_page_does_not_ask(window, answers, qtbot, monkeypatch):
    change_settings(window, qtbot)
    opened = []
    monkeypatch.setattr(main_window_module, 'run_dialog', opened.append)

    window.act_old_files.trigger()

    assert len(opened) == 1
    assert answers[1] == []


@pytest.fixture
def restarts(monkeypatch):
    started = []
    monkeypatch.setattr(main_window_module, 'start_moodle_dl_again', lambda: started.append(True) is None)
    return started


def leave(window, reason: str) -> None:
    if reason == 'close':
        window.close()
    elif reason == 'restart':
        window._on_restart()
    else:
        window.act_logout.trigger()


BUTTONS = {
    'close': ['Stay here', 'Close without saving', 'Save and close'],
    'restart': ['Stay here', 'Restart without saving', 'Save and restart'],
    'log out': ['Stay logged in', 'Log out without saving', 'Save and log out'],
}


def is_left(window) -> bool:
    return not window.isVisible() or window.stack.currentIndex() == window.PAGE_LOGIN


@pytest.mark.parametrize('reason', BUTTONS)
@pytest.mark.parametrize('answer', [STAY, LOSE, SAVE])
def test_closing_asks_once_and_the_buttons_say_what_follows(window, answers, qtbot, workdir, restarts, reason, answer):
    change_settings(window, qtbot)
    closed = []
    window.closing.connect(lambda: closed.append(True))

    answers[0].append(answer)
    leave(window, reason)

    [(title, text, buttons)] = answers[1]
    assert buttons == BUTTONS[reason]
    assert text.endswith(text_for('Settings'))
    assert (title == 'Log out?') == (reason == 'log out')
    assert is_left(window) == (answer != STAY)
    assert bool(restarts) == (reason == 'restart' and answer != STAY)
    assert (saved(workdir).get('max_parallel_downloads') == 3) == (answer == SAVE)
    if answer == STAY:
        assert closed == []
        assert window.settings_page.has_unsaved_changes()


@pytest.mark.parametrize('reason', BUTTONS)
def test_nothing_closes_if_saving_fails(window, answers, qtbot, restarts, full_disk, reason):
    page = change_settings(window, qtbot)

    answers[0].append(SAVE)
    leave(window, reason)

    assert not is_left(window)
    assert restarts == []
    assert page.save_bar.message.text().startswith('This could not be saved.')


def test_closing_without_a_change_asks_nothing(window, answers, qtbot):
    window.act_settings.trigger()

    window.close()

    assert not window.isVisible()
    assert answers[1] == []


@pytest.mark.parametrize('reason', BUTTONS)
def test_during_a_download_there_is_one_question_too(window, answers, qtbot, restarts, stalled_files, reason):
    stalled_files.update({'intro.pdf', 'sheet.pdf'})
    window.download_page.start_btn.click()
    qtbot.waitUntil(lambda: window.download_page._download_service is not None, timeout=WAIT_MS)
    change_settings(window, qtbot)
    pending, questions = answers

    pending.append(STAY)
    leave(window, reason)
    is_download_running = window.download_page.is_downloading
    pending.append(LOSE)
    leave(window, reason)

    assert len(questions) == 2
    title, text, buttons = questions[0]
    if reason == 'close':
        assert text == text_for('Settings')
    else:
        assert text.startswith('Running downloads are cancelled.')
        assert text.endswith(text_for('Settings'))
    if reason == 'restart':
        assert (title, buttons[0]) == ('Restart Moodle-DL?', 'Not now')
    assert is_download_running
    assert is_left(window)


def test_the_window_hears_of_the_end_of_the_session(qapp, qtbot, workdir):
    end_of_the_session = SIGNAL('commitDataRequest(QSessionManager&)')
    receivers_before = qapp.receivers(end_of_the_session)

    window = MainWindow(make_opts(workdir))
    qtbot.addWidget(window)

    assert qapp.receivers(end_of_the_session) == receivers_before + 1


def test_a_shutdown_of_the_computer_is_not_held_up(window, answers, qtbot, qapp):
    change_settings(window, qtbot)

    window._on_end_of_the_session(None)
    window.close()

    assert not window.isVisible()
    assert answers[1] == []


def test_after_a_restart_that_failed_the_changes_are_still_there(window, answers, qtbot, monkeypatch):
    page = change_settings(window, qtbot)
    monkeypatch.setattr(main_window_module, 'start_moodle_dl_again', lambda: False)
    monkeypatch.setattr(main_window_module, 'tell', lambda *_: None)

    answers[0].extend([LOSE, STAY])
    window._on_restart()
    window.close()

    assert window.isVisible()
    assert page.has_unsaved_changes()


def test_switching_the_folder_asks_when_the_button_is_pressed(answers, qtbot, fake_moodle, workdir):
    fake_moodle.add_course(303, 'Databases', [])
    write_config(workdir, fake_moodle)
    memory = FolderMemory()
    memory.remember(workdir, True)
    place = WindowOfAFolder()
    place.take(workdir)
    window = DesktopWindow(options_without_a_folder(), memory, place)
    place.setParent(window)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: not window.download_page._workers.is_running, timeout=WAIT_MS)
    page = change_settings(window, qtbot)

    answers[0].extend([STAY, LOSE])
    page.switch_folder_btn.click()
    is_folder_page_open = window._folder_page is not None
    page.switch_folder_btn.click()

    assert not is_folder_page_open
    assert window._folder_page is not None
    assert not page.has_unsaved_changes()


@pytest.mark.parametrize('font', ['normal', 'large'])
def test_the_questions_fit_into_a_small_window(request, german, answers, qtbot, stalled_files, font):
    if font == 'large':
        request.getfixturevalue('large_font')
    window: QWidget = request.getfixturevalue('window_with_courses')
    stalled_files.update({'intro.pdf', 'sheet.pdf'})
    window.download_page.start_btn.click()
    page = change_courses(window, qtbot)
    pending, questions = answers

    pending += [STAY, STAY, STAY]
    for reason in ('restart', 'log out'):
        leave(window, reason)
    window.act_download.trigger()
    shot(window, f'courses-with-changes-{font}')

    assert questions[1][2] == ['Angemeldet bleiben', 'Ohne Speichern abmelden', 'Speichern und abmelden']
    assert pages_that_scroll_sideways(window) == []
    page.discard_changes()
