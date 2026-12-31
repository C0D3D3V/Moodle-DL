"""A login that has expired, and one with another account than before."""

import json
import threading

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QDialog  # noqa: E402

from moodle_dl.core.login_ways import LoginWay  # noqa: E402
from moodle_dl.core.site_check import SiteCheckKind  # noqa: E402
from moodle_dl.failures import ExpiredLoginError  # noqa: E402
from moodle_dl.gui.gui_settings import remember_login_way  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.widgets.adaptive import TextLabel  # noqa: E402
from tests.conftest import make_opts, write_config  # noqa: E402
from tests.fake_moodle import TOKEN  # noqa: E402
from tests.gui.helpers import (  # noqa: E402
    WAIT_MS,
    add_course,
    answer_for,
    choose_way,
    enter_password,
    let_qt_finish,
    open_built_in_browser,
    open_ways,
    shot,
    wait_for_the_login,
)
from tests.gui.layout_checks import cut_off_texts, pages_that_scroll_sideways  # noqa: E402
from tests.gui.test_login_ways import fail_check, fields_and_buttons, fill_the_disk, focused  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture
def expired(qtbot, workdir, https_moodle):
    "The window with a list of files, whose saved login Moodle does not accept any more."
    add_course(https_moodle)
    write_config(workdir, https_moodle, use_http=False, userid=https_moodle.user_id)
    main_window = MainWindow(make_opts(workdir, '--skip-cert-verify'))
    qtbot.addWidget(main_window)
    main_window.resize(800, 600)
    main_window.show()
    page = main_window.download_page
    qtbot.waitUntil(lambda: page.start_btn.isEnabled() and not page._workers.is_running, timeout=WAIT_MS)
    with qtbot.waitActive(main_window, timeout=WAIT_MS):
        main_window.activateWindow()
    return main_window


def scans_of(site) -> int:
    return len(site.calls_of('core_enrol_get_users_courses'))


def ask_for_new_login(main_window, qtbot) -> None:
    main_window.ask_for_new_login(ExpiredLoginError())
    wait_for_the_login(main_window.login_page, qtbot)


LAST_WAYS = {
    'password': (LoginWay.PASSWORD, 0, 'username', False),
    'provider': (LoginWay.PROVIDER, 2, 'provider_2', False),
    'one of the other ways': (LoginWay.TOKEN, 0, 'other_way_token', True),
    'a provider that is gone': (LoginWay.PROVIDER, 9, 'provider_1', False),
}


@pytest.mark.parametrize(('way', 'provider_id', 'focus', 'are_others_open'), LAST_WAYS.values(), ids=LAST_WAYS)
def test_the_way_of_the_last_login_is_ready(expired, qtbot, https_moodle, way, provider_id, focus, are_others_open):
    https_moodle.web_login.offer(('Microsoft', 'Nordhaven'))
    remember_login_way(https_moodle.domain, way, provider_id)

    ask_for_new_login(expired, qtbot)

    step = expired.login_page.ways_step
    texts = [label.text() for label in step.findChildren(TextLabel)]
    assert expired.stack.currentIndex() == MainWindow.PAGE_LOGIN
    assert 'Log in again' in texts
    assert 'Your login has expired. That is normal after some weeks. Your files and settings stay.' in texts
    assert focused(expired) == focus
    assert ('other_way_token' in fields_and_buttons(step)) is are_others_open
    assert fields_and_buttons(step)[-1] == 'back_to_files'


def test_a_normal_login_begins_with_the_first_way(login_page, qtbot, fake_moodle):
    remember_login_way(fake_moodle.domain, LoginWay.TOKEN)

    open_ways(login_page, qtbot, fake_moodle.base_url)

    assert focused(login_page) == 'username'


def test_the_saved_moodle_is_shown_while_it_is_asked(expired, qtbot, https_moodle):
    may_answer = threading.Event()
    answer = https_moodle.web_login._tell_public_config
    https_moodle.web_login._tell_public_config = lambda request: may_answer.wait(WAIT_MS / 1000) and answer(request)

    expired.ask_for_new_login(ExpiredLoginError())
    let_qt_finish()
    step = expired.login_page.saved_moodle_step
    texts = [label.text() for label in step.findChildren(TextLabel) if label.isVisibleTo(step)]
    focus = focused(expired)
    shot(expired, 'login-again-checking')
    qtbot.keyClick(step.back_to_files_btn, Qt.Key.Key_Escape)
    may_answer.set()
    wait_for_the_login(expired.login_page, qtbot)
    let_qt_finish()

    assert https_moodle.domain in texts
    assert 'Looking for your Moodle...' in texts
    assert focus == 'back_to_files'
    assert expired.stack.currentIndex() == MainWindow.PAGE_DOWNLOAD
    assert expired.login_page.ways_step is None


@pytest.mark.parametrize('leave', ['button', 'escape', 'after a failed check'])
def test_back_to_the_files_keeps_the_list_and_the_old_login(expired, qtbot, https_moodle, workdir, monkeypatch, leave):
    before = (workdir / 'config.json').read_bytes()
    rows, scans = expired.download_page._preview_model.rowCount(), scans_of(https_moodle)
    if leave == 'after a failed check':
        fail_check(monkeypatch, SiteCheckKind.NOT_REACHABLE)
    ask_for_new_login(expired, qtbot)
    login_page = expired.login_page
    could_navigate = expired.act_settings.isEnabled()

    if leave == 'button':
        login_page.ways_step.back_to_files_btn.click()
    else:
        qtbot.keyClick(expired.focusWidget(), Qt.Key.Key_Escape)
    let_qt_finish()

    assert not could_navigate
    assert expired.stack.currentIndex() == MainWindow.PAGE_DOWNLOAD
    assert expired.act_settings.isEnabled()
    assert expired.download_page._preview_model.rowCount() == rows == 1
    assert scans_of(https_moodle) == scans
    assert (workdir / 'config.json').read_bytes() == before


def test_a_failed_check_shows_the_address_and_the_error(expired, qtbot, https_moodle, monkeypatch):
    fail_check(monkeypatch, SiteCheckKind.NOT_REACHABLE)

    ask_for_new_login(expired, qtbot)

    step = expired.login_page.address_step
    assert expired.login_page._views.currentWidget() is step
    assert step.headline.text() == 'Log in again'
    assert step.url_input.selectedText() == https_moodle.base_url
    assert step.message.text().startswith('Nothing answers at this address.')
    assert step.back_to_files_btn.isVisible()


def test_the_first_step_is_ready_again_after_leaving_it_during_a_check(expired, qtbot, https_moodle, monkeypatch):
    with monkeypatch.context() as patch:
        fail_check(patch, SiteCheckKind.NOT_REACHABLE)
        ask_for_new_login(expired, qtbot)
    may_answer = threading.Event()
    answer = https_moodle.web_login._tell_public_config
    https_moodle.web_login._tell_public_config = lambda request: may_answer.wait(WAIT_MS / 1000) and answer(request)
    page = expired.login_page
    step = page.address_step

    step.continue_btn.click()
    step.back_to_files_btn.click()
    may_answer.set()
    page.show_logged_out()

    assert not step.url_input.isReadOnly()
    assert step.continue_btn.isEnabled()
    assert step.cancel_btn.isHidden()
    assert step.message.isHidden()


def test_the_scan_goes_on_after_the_login(expired, qtbot, https_moodle):
    scans = scans_of(https_moodle)
    ask_for_new_login(expired, qtbot)
    page = expired.download_page

    enter_password(expired.login_page, https_moodle.username, https_moodle.password)
    qtbot.waitUntil(lambda: scans_of(https_moodle) > scans and not page._workers.is_running, timeout=WAIT_MS)
    let_qt_finish()

    assert expired.stack.currentIndex() == MainWindow.PAGE_DOWNLOAD
    assert page.login_message.text() == 'You are logged in again.'
    assert page._preview_model.rowCount() == 1
    assert expired.act_settings.isEnabled()
    shot(expired, 'logged-in-again')
    page.scan_btn.click()
    assert page.login_message.isHidden()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)


@pytest.mark.parametrize('font', ['normal', 'large'])
@pytest.mark.parametrize('language', ['english', 'german'])
def test_the_page_for_a_new_login_fits_into_a_small_window(request, qtbot, https_moodle, language, font):
    if language == 'german':
        request.getfixturevalue('german')
    if font == 'large':
        request.getfixturevalue('large_font')
    expired = request.getfixturevalue('expired')
    https_moodle.web_login.offer(('Microsoft',))

    ask_for_new_login(expired, qtbot)
    let_qt_finish()

    shot(expired, f'login-again-{language}-{font}')
    assert cut_off_texts(expired) + pages_that_scroll_sideways(expired) == []


# --- Another account ---


@pytest.fixture
def page_of_somebody_else(login_page, workdir, fake_moodle, qtbot):
    write_config(workdir, fake_moodle, token='tokenofsomebodyelse', userid=9)
    login_page.config.load()
    open_ways(login_page, qtbot, fake_moodle.base_url)
    return login_page


@pytest.fixture
def answer_question(monkeypatch):
    "Returns the questions that were asked, and a function that sets the key for the answer."
    questions, keys = [], [Qt.Key.Key_Escape]

    def show(dialog):
        questions.append((dialog.accessibleName(), dialog.accessibleDescription()))
        dialog.show()
        let_qt_finish()
        shot(dialog, 'login-another-account')
        QTest.keyClick(dialog.focusWidget(), keys[0])
        return dialog.result()

    monkeypatch.setattr(QDialog, 'exec', show)
    return questions, keys


def log_in_by(page, qtbot, way: str) -> None:
    if way == 'password':
        enter_password(page, 'student', 'correct horse')
    elif way == 'token':
        choose_way(page, LoginWay.TOKEN)
        page.token_login.token_input.setText(TOKEN)
        page.token_login.login_btn.click()
    else:
        view = open_built_in_browser(page, qtbot)
        view.answer_received.emit(answer_for(view.web_login))
    wait_for_the_login(page, qtbot)


# Enter presses the button that keeps the old login.
@pytest.mark.parametrize('key', [Qt.Key.Key_Escape, Qt.Key.Key_Return])
@pytest.mark.parametrize('way', ['password', 'token', 'login page'])
def test_another_account_is_saved_only_if_the_user_agrees(
    page_of_somebody_else, qtbot, workdir, answer_question, way, key
):
    page = page_of_somebody_else
    before = (workdir / 'config.json').read_bytes()
    questions, keys = answer_question
    keys[0] = key
    successes = []
    page.login_successful.connect(lambda: successes.append(1))

    log_in_by(page, qtbot, way)
    let_qt_finish()

    ((title, text),) = questions
    step = page.ways_step
    assert title == 'This is another account'
    assert text.startswith(f'You are now Robin Example. The folder {workdir} belongs to another account')
    assert (workdir / 'config.json').read_bytes() == before
    assert successes == []
    assert page._views.currentWidget() is step
    assert (step.username_input.text(), step.password_input.text()) == ('', '')
    assert (step.news.text(), step.news.level) == ('Nothing was changed.', 'info')
    assert page.token_login is None
    assert focused(page) == 'username'


def test_the_user_can_agree_to_another_account(page_of_somebody_else, qtbot, workdir, monkeypatch):
    monkeypatch.setattr(QDialog, 'exec', lambda _dialog: QDialog.DialogCode.Accepted)

    with qtbot.waitSignal(page_of_somebody_else.login_successful, timeout=WAIT_MS):
        enter_password(page_of_somebody_else, 'student', 'correct horse')

    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    assert (saved['token'], saved['userid']) == (TOKEN, 7)


@pytest.mark.parametrize('has_name', [True, False])
@pytest.mark.parametrize(
    ('can_switch_folder', 'way_out'),
    [
        (True, 'For a second account, go back to your files and switch the folder in the settings.'),
        (False, 'For a second account, start Moodle-DL with another folder.'),
    ],
)
def test_the_question_names_a_way_that_this_window_has(
    page_of_somebody_else, qtbot, fake_moodle, answer_question, can_switch_folder, way_out, has_name
):
    page = page_of_somebody_else
    page._can_switch_folder = can_switch_folder
    if not has_name:
        fake_moodle.full_name = ''

    log_in_by(page, qtbot, 'password')

    (((_, text),), _) = answer_question
    assert text.startswith('You are now Robin Example. The folder ' if has_name else 'The folder ')
    assert text.endswith(f'Both would be mixed. {way_out}')


@pytest.mark.parametrize('font', ['normal', 'large'])
def test_the_question_about_another_account_fits(request, qtbot, monkeypatch, german, font):
    if font == 'large':
        request.getfixturevalue('large_font')
    page = request.getfixturevalue('page_of_somebody_else')
    page._can_switch_folder = True
    problems = []

    def look(dialog):
        dialog.show()
        let_qt_finish()
        shot(dialog, f'login-another-account-german-{font}')
        problems.append(cut_off_texts(dialog) + pages_that_scroll_sideways(dialog))
        return dialog.result()

    monkeypatch.setattr(QDialog, 'exec', look)
    log_in_by(page, qtbot, 'password')

    assert problems == [[]]


def test_another_account_that_was_not_saved_does_not_count(expired, qtbot, https_moodle, monkeypatch):
    monkeypatch.setattr(QDialog, 'exec', lambda _dialog: QDialog.DialogCode.Accepted)
    own_id = https_moodle.user_id
    ask_for_new_login(expired, qtbot)
    page = expired.login_page

    https_moodle.user_id = own_id + 1
    with monkeypatch.context() as patch:
        fill_the_disk(https_moodle, patch)
        enter_password(page, https_moodle.username, https_moodle.password)
        wait_for_the_login(page, qtbot)
    error = page.ways_step.password_message.text()
    https_moodle.user_id = own_id
    enter_password(page, https_moodle.username, https_moodle.password)
    qtbot.waitUntil(lambda: expired.stack.currentIndex() != MainWindow.PAGE_LOGIN, timeout=WAIT_MS)

    assert error.startswith('This could not be saved.')
    assert expired.stack.currentIndex() == MainWindow.PAGE_DOWNLOAD
    qtbot.waitUntil(lambda: not expired.download_page._workers.is_running, timeout=WAIT_MS)


def test_the_window_forgets_the_files_of_the_old_account(expired, qtbot, https_moodle, monkeypatch):
    monkeypatch.setattr(QDialog, 'exec', lambda _dialog: QDialog.DialogCode.Accepted)
    https_moodle.user_id = 8
    ask_for_new_login(expired, qtbot)

    enter_password(expired.login_page, https_moodle.username, https_moodle.password)
    qtbot.waitUntil(lambda: expired.stack.currentIndex() == MainWindow.PAGE_CONFIG, timeout=WAIT_MS)

    assert expired.download_page._preview_model.rowCount() == 0
    qtbot.waitUntil(lambda: not expired.config_page._workers.is_running, timeout=WAIT_MS)
