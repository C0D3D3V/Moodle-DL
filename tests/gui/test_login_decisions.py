"""What the login page asks before anything secret is sent or saved, and a logout that fails."""

import json
import logging

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QDialog, QPlainTextEdit  # noqa: E402

from moodle_dl.core.login_ways import LoginWay  # noqa: E402
from tests.conftest import write_config  # noqa: E402
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN  # noqa: E402
from tests.fake_web_login import PUBLIC_CONFIG  # noqa: E402
from tests.gui.helpers import (  # noqa: E402
    WAIT_MS,
    answer_for,
    choose_way,
    enter_password,
    let_qt_finish,
    open_built_in_browser,
    open_ways,
    pieces_in,
    shot,
    wait_for_the_login,
)

pytestmark = pytest.mark.gui

PASSWORD = 'correct horse'
ONLY_HTTP = (
    'This Moodle does not encrypt the connection. Others in the same network could read your password.'
    ' Nothing has been sent yet.'
)
OTHER_ADDRESS = (
    'This Moodle has another address than the one you entered: {}. The connection there is not encrypted.'
    ' Go on only if you know this address.'
)
ASK_FOR_THE_SETTINGS = f'GET {PUBLIC_CONFIG}'
ASK_FOR_A_TOKEN = 'POST /login/token.php'
ASK_FOR_THE_ACCOUNT = 'POST /webservice/rest/server.php'


def enter_token(page, _qtbot) -> None:
    choose_way(page, LoginWay.TOKEN)
    page.token_login.token_input.setText(TOKEN)
    page.token_login.login_btn.click()


def enter_answer(page, qtbot) -> None:
    view = open_built_in_browser(page, qtbot)
    view.answer_received.emit(answer_for(view.web_login))


# How to log in, and what is sent then
LOGINS = {
    'password': (lambda page, _: enter_password(page, 'student', PASSWORD), [ASK_FOR_A_TOKEN, ASK_FOR_THE_ACCOUNT]),
    'token': (enter_token, [ASK_FOR_THE_ACCOUNT]),
    'login page': (enter_answer, [ASK_FOR_THE_ACCOUNT]),
}


def wait_for_question(page, qtbot) -> None:
    qtbot.waitUntil(
        lambda: page.address_step.accept_http_btn.isVisible() and not page._workers.is_running, timeout=WAIT_MS
    )


def names_of(requests: list[str]) -> list[str]:
    return [request.partition('?')[0] for request in requests]


def go_on_without_encryption(page, qtbot) -> None:
    page.address_step.accept_http_btn.click()
    qtbot.waitUntil(lambda: page.ways_step is not None and not page._workers.is_running, timeout=WAIT_MS)


@pytest.mark.parametrize(('log_in', 'sent'), LOGINS.values(), ids=LOGINS)
def test_only_the_button_goes_on_without_encryption(login_page, qtbot, fake_moodle, log_in, sent):
    step = login_page.address_step
    step.url_input.setText(fake_moodle.base_url)
    step.continue_btn.click()
    wait_for_question(login_page, qtbot)
    question = step.message.text(), step.message.level
    focused = login_page.window().focusWidget()

    # Enter or the same button again only ask again.
    qtbot.keyClick(step.url_input, Qt.Key.Key_Return)
    wait_for_question(login_page, qtbot)
    step.continue_btn.click()
    wait_for_question(login_page, qtbot)
    before = names_of(fake_moodle.requests)
    go_on_without_encryption(login_page, qtbot)
    check = names_of(fake_moodle.requests)[len(before) :]
    fake_moodle.requests.clear()
    with qtbot.waitSignal(login_page.login_successful, timeout=WAIT_MS):
        log_in(login_page, qtbot)

    assert question == (ONLY_HTTP, 'warning')
    assert focused is step.url_input
    assert before == [ASK_FOR_THE_SETTINGS] * 3
    # Once more without the consent, and then with it
    assert check == [ASK_FOR_THE_SETTINGS] * 2
    assert names_of(fake_moodle.requests) == sent


def test_another_address_without_encryption_is_seen_before_anything_secret_is_sent(login_page, qtbot, fake_moodle):
    typed = fake_moodle.base_url.replace('127.0.0.1', 'localhost')
    step = login_page.address_step
    step.url_input.setText(typed)

    step.continue_btn.click()
    wait_for_question(login_page, qtbot)
    question = step.message.text()
    go_on_without_encryption(login_page, qtbot)
    warning = login_page.ways_step.address_warning.text()
    login_page.ways_step.other_address_btn.click()
    typed_again = step.url_input.selectedText()
    step.continue_btn.click()
    wait_for_question(login_page, qtbot)

    assert question == step.message.text() == ONLY_HTTP
    assert warning == OTHER_ADDRESS.format(fake_moodle.domain)
    assert typed_again == typed
    assert set(names_of(fake_moodle.requests)) == {ASK_FOR_THE_SETTINGS}


def test_a_change_of_the_address_takes_the_question_away(login_page, qtbot, fake_moodle):
    step = login_page.address_step
    step.url_input.setText(fake_moodle.base_url)
    step.continue_btn.click()
    wait_for_question(login_page, qtbot)

    step.url_input.setText('moodle.invalid')

    assert step.accept_http_btn.isHidden()
    assert step.message.isHidden()


def test_the_consent_counts_only_for_its_address(login_page, qtbot, fake_moodle):
    step = login_page.address_step
    step.url_input.setText(fake_moodle.base_url)
    step.continue_btn.click()
    wait_for_question(login_page, qtbot)
    go_on_without_encryption(login_page, qtbot)
    for _ in range(2):
        # A wrong password needs no second question.
        enter_password(login_page, 'student', 'wrong')
        wait_for_the_login(login_page, qtbot)
    login_page.ways_step.other_address_btn.click()

    step.url_input.setText(fake_moodle.base_url + 'my/')
    step.continue_btn.click()
    wait_for_question(login_page, qtbot)

    assert names_of(fake_moodle.requests).count(ASK_FOR_A_TOKEN) == 2


def test_after_a_logout_the_page_asks_again(login_page, qtbot, fake_moodle):
    open_ways(login_page, qtbot, fake_moodle.base_url)
    with qtbot.waitSignal(login_page.login_successful, timeout=WAIT_MS):
        enter_password(login_page, 'student', PASSWORD)
    fake_moodle.requests.clear()

    login_page.show_logged_out()
    sent_by_itself = list(fake_moodle.requests)
    login_page.address_step.continue_btn.click()
    wait_for_question(login_page, qtbot)

    assert sent_by_itself == []
    assert names_of(fake_moodle.requests) == [ASK_FOR_THE_SETTINGS]


# --- Cookies of another account that can not be deleted ---


@pytest.fixture
def page_of_somebody_else(login_page, qtbot, workdir, fake_moodle):
    write_config(workdir, fake_moodle, token='tokenofsomebodyelse', userid=9)
    login_page.config.load()
    open_ways(login_page, qtbot, fake_moodle.base_url)
    return login_page


@pytest.mark.parametrize('way', LOGINS)
@pytest.mark.parametrize('tries_again', [True, False])
def test_a_login_waits_for_the_cookies_of_somebody_else(
    page_of_somebody_else, qtbot, workdir, fake_moodle, monkeypatch, way, tries_again
):
    page = page_of_somebody_else
    before = (workdir / 'config.json').read_bytes()
    ways_step = page.ways_step
    successes, shown = [], []
    page.login_successful.connect(lambda: successes.append(True))

    def fail(*_):
        raise PermissionError(13, 'Permission denied', 'Cookies.txt')

    def answer(dialog):
        if dialog.accessibleName() == 'This is another account':
            return QDialog.DialogCode.Accepted
        shown.append((dialog.accessibleName(), dialog.findChild(QPlainTextEdit).toPlainText()))
        shot(dialog, f'login-old-cookies-{len(shown)}')
        fake_moodle.requests.clear()
        if len(shown) == 2:
            failure.undo()
        return QDialog.DialogCode.Accepted if tries_again else QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, 'exec', answer)
    with pytest.MonkeyPatch.context() as failure:
        failure.setattr('moodle_dl.core.login.remove_cookies_of', fail)
        LOGINS[way][0](page, qtbot)
        qtbot.waitUntil(lambda: bool(shown) and not page._workers.is_running, timeout=WAIT_MS)
        let_qt_finish()

    assert [title for title, _ in shown] == ['You are not logged in yet'] * (2 if tries_again else 1)
    assert all('Cookies.txt' in details and not pieces_in(details, TOKEN) for _, details in shown)
    assert successes == [True] * tries_again
    # Nobody has to type or to open the browser once more.
    assert fake_moodle.requests == []
    if tries_again:
        assert page.config.get_token() == TOKEN
        return
    assert (workdir / 'config.json').read_bytes() == before
    assert page.ways_step is ways_step
    assert all(way_btn.isEnabled() for way_btn in ways_step.way_buttons)
    if way == 'password':
        assert (ways_step.username_input.text(), ways_step.password_input.text()) == ('student', PASSWORD)
    elif way == 'token':
        assert page.token_login.token_input.text() == TOKEN
        assert page.token_login.login_btn.isEnabled()


# --- A logout that fails ---


@pytest.fixture
def logged_in(window, workdir, fake_moodle, monkeypatch, qtbot):
    write_config(workdir, fake_moodle)
    (workdir / 'Cookies.txt').write_text(
        '# Netscape HTTP Cookie File\n127.0.0.1\tFALSE\t/\tFALSE\t0\tMoodleSession\tx\n', encoding='utf-8'
    )
    monkeypatch.setattr('moodle_dl.gui.main_window.confirm', lambda *_, **__: True)
    main_window = window()
    qtbot.waitUntil(lambda: not main_window.download_page._workers.is_running, timeout=WAIT_MS)
    return main_window


PLACES = {
    'cookies': ('moodle_dl.moodle.cookie_file.replace_private_file', 'Cookies.txt'),
    'config': ('moodle_dl.config_file.replace_private_file', 'config.json'),
}


@pytest.mark.parametrize('place', PLACES)
@pytest.mark.parametrize('tries_again', [True, False])
def test_a_logout_that_fails_can_be_tried_again(logged_in, workdir, monkeypatch, caplog, place, tries_again):
    caplog.set_level(logging.DEBUG)
    target, name = PLACES[place]
    before = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    shown = []

    def answer(dialog):
        shown.append((dialog.accessibleName(), dialog.details.toPlainText()))
        shot(dialog, f'logout-failed-{len(shown)}')
        if not tries_again:
            return QDialog.DialogCode.Rejected
        if len(shown) == 2:
            failure.undo()
        return QDialog.DialogCode.Accepted

    def fail(*_, **__):
        raise PermissionError(13, 'Permission denied', name)

    monkeypatch.setattr(QDialog, 'exec', answer)
    with pytest.MonkeyPatch.context() as failure:
        failure.setattr(target, fail)
        logged_in.act_logout.trigger()

    assert [title for title, _ in shown] == ['You are still logged in'] * (2 if tries_again else 1)
    assert all(name in details and not pieces_in(details, TOKEN, PRIVATE_TOKEN) for _, details in shown)
    saved = json.loads((workdir / 'config.json').read_text(encoding='utf-8'))
    is_login_page = logged_in.stack.currentIndex() == logged_in.PAGE_LOGIN
    assert is_login_page is tries_again
    assert logged_in.act_settings.isEnabled() is not tries_again
    if tries_again:
        assert not {'token', 'privatetoken', 'userid', 'version'} & set(saved)
        assert 'MoodleSession' not in (workdir / 'Cookies.txt').read_text(encoding='utf-8')
        assert logged_in.login_page.address_step.logged_out_message.text() == 'You are logged out.'
    else:
        assert saved == before
    let_qt_finish()
