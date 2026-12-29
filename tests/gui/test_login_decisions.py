"""What the login page asks about the address before anything secret is sent, and a logout that fails."""

import json
import logging

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QDialog  # noqa: E402

from moodle_dl.config import ConfigHelper  # noqa: E402
from moodle_dl.gui.pages import login_in_built_in_browser  # noqa: E402
from moodle_dl.gui.pages.login_page import LoginPage  # noqa: E402
from tests.conftest import make_opts, write_config  # noqa: E402
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN  # noqa: E402
from tests.fake_web_login import PUBLIC_CONFIG  # noqa: E402
from tests.gui.fake_browser import FakeWebLoginView  # noqa: E402
from tests.gui.helpers import WAIT_MS, accept_http, answer_for, let_qt_finish, pieces_in, shot  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, is_in_sight, pages_that_scroll_sideways  # noqa: E402

pytestmark = pytest.mark.gui

PASSWORD = 'correct horse'
ONLY_HTTP = (
    'This Moodle does not encrypt the connection. Others in the same network could read your password.'
    ' Nothing has been sent yet.'
)
OTHER_ADDRESS = (
    'This Moodle has another address than the one you entered: {}. Go on only if you know it.'
    ' Nothing has been sent yet.'
)
ASK_FOR_THE_SETTINGS = f'GET {PUBLIC_CONFIG}'
ASK_FOR_A_TOKEN = 'POST /login/token.php'
ASK_FOR_THE_ACCOUNT = 'POST /webservice/rest/server.php'


@pytest.fixture
def page(qtbot, workdir, fake_moodle, monkeypatch):
    monkeypatch.setattr(login_in_built_in_browser, 'WebLoginView', FakeWebLoginView)
    opts = make_opts(workdir)
    new_page = LoginPage(ConfigHelper(opts), opts)
    qtbot.addWidget(new_page)
    new_page.resize(800, 600)
    new_page.show()
    new_page.url_input.setText(fake_moodle.base_url)
    new_page.username_input.setText('student')
    new_page.password_input.setText(PASSWORD)
    new_page.token_input.setText(TOKEN)
    return new_page


def is_browser_open(page) -> bool:
    return page.built_in_browser.web_view is not None


# The card of the way, its button, the requests after the decision and the sign of its end
WAYS = {
    'password': ('normal', 'login_btn', [ASK_FOR_A_TOKEN, ASK_FOR_THE_ACCOUNT], lambda page: page.config.is_present()),
    'token': ('token', 'token_login_btn', [ASK_FOR_THE_ACCOUNT], lambda page: page.config.is_present()),
    'login page': ('sso', 'sso_open_btn', [], is_browser_open),
    'normal browser': ('sso', 'normal_browser_btn', [], lambda page: page.normal_browser is not None),
}


def press(page, way: str) -> None:
    card, pressed, _, _ = WAYS[way]
    page.login_methods[card].radio.click()
    getattr(page, pressed).click()


def wait_for_question(page, qtbot) -> None:
    qtbot.waitUntil(lambda: page._answers.isVisible() and not page._workers.is_running, timeout=WAIT_MS)


def names_of(requests: list[str]) -> list[str]:
    return [request.partition('?')[0] for request in requests]


@pytest.mark.parametrize('way', WAYS)
def test_only_the_button_goes_on_without_encryption(page, qtbot, fake_moodle, way):
    press(page, way)
    wait_for_question(page, qtbot)
    question = page.address_status.text(), page.address_status.level
    focused = page.window().focusWidget()

    # Pressing the same button or Enter again only asks again.
    qtbot.keyClick(page.url_input, Qt.Key.Key_Return)
    wait_for_question(page, qtbot)
    getattr(page, WAYS[way][1]).click()
    wait_for_question(page, qtbot)
    before = names_of(fake_moodle.requests)
    fake_moodle.requests.clear()
    page.accept_http_btn.click()
    qtbot.waitUntil(lambda: WAYS[way][3](page) and not page._workers.is_running, timeout=WAIT_MS)

    assert question == (ONLY_HTTP, 'warning')
    assert focused is page.url_input
    assert before == [ASK_FOR_THE_SETTINGS] * 3
    assert names_of(fake_moodle.requests) == [ASK_FOR_THE_SETTINGS, *WAYS[way][2]]
    assert page._answers.isHidden()


@pytest.mark.parametrize('way', WAYS)
def test_another_address_is_used_only_after_its_button(page, qtbot, fake_moodle, way):
    typed = fake_moodle.base_url.replace('127.0.0.1', 'localhost')
    page.url_input.setText(typed)
    press(page, way)
    wait_for_question(page, qtbot)
    question, address = page.address_status.text(), page.url_input.text()
    could_accept_http = page.accept_http_btn.isVisible()
    page.use_address_btn.click()
    real_address = page.url_input.text()
    wait_for_question(page, qtbot)
    second_question = page.address_status.text()
    before = names_of(fake_moodle.requests)

    page.accept_http_btn.click()
    qtbot.waitUntil(lambda: WAYS[way][3](page) and not page._workers.is_running, timeout=WAIT_MS)

    assert (question, address, could_accept_http) == (OTHER_ADDRESS.format(fake_moodle.domain), typed, False)
    assert (second_question, real_address) == (ONLY_HTTP, fake_moodle.base_url)
    assert set(before) == {ASK_FOR_THE_SETTINGS}


@pytest.mark.parametrize('change', ['address', 'way'])
def test_a_change_takes_the_question_away(page, qtbot, change):
    press(page, 'password')
    wait_for_question(page, qtbot)

    if change == 'address':
        page.url_input.setText('moodle.invalid')
    else:
        page.login_methods['token'].radio.click()

    assert page._answers.isHidden()
    assert page.address_status.isHidden()


def test_the_consent_counts_only_for_its_address(page, qtbot, fake_moodle):
    page.password_input.setText('wrong')
    press(page, 'password')
    wait_for_question(page, qtbot)
    page.accept_http_btn.click()
    qtbot.waitUntil(lambda: page.normal_status.level == 'error', timeout=WAIT_MS)
    # A wrong password needs no second question.
    page.login_btn.click()
    assert not page.login_btn.isEnabled()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    was_asked_again = page._answers.isVisible()

    page.url_input.setText(fake_moodle.base_url + 'my/')
    page.login_btn.click()
    wait_for_question(page, qtbot)

    assert not was_asked_again
    assert fake_moodle.requests.count(ASK_FOR_A_TOKEN) == 2


def test_after_a_logout_the_page_asks_again(page, qtbot, fake_moodle):
    press(page, 'password')
    wait_for_question(page, qtbot)
    with qtbot.waitSignal(page.login_successful, timeout=WAIT_MS):
        page.accept_http_btn.click()
    page.show_logged_out()
    page.password_input.setText(PASSWORD)
    fake_moodle.requests.clear()

    page.login_btn.click()
    wait_for_question(page, qtbot)

    assert names_of(fake_moodle.requests) == [ASK_FOR_THE_SETTINGS]


@pytest.mark.parametrize('way', WAYS)
def test_the_address_can_not_be_changed_during_the_check(page, qtbot, way):
    press(page, way)
    could_change = not page.url_input.isReadOnly()
    wait_for_question(page, qtbot)

    assert not could_change
    assert not page.url_input.isReadOnly()


# --- Cookies of another account that can not be deleted ---


def enter_answer(page, qtbot) -> None:
    press(page, 'login page')
    qtbot.waitUntil(lambda: is_browser_open(page), timeout=WAIT_MS)
    page.built_in_browser.web_view.answer_received.emit(answer_for(page.built_in_browser.web_view.web_login))


LOGINS = {
    'password': lambda page, _qtbot: press(page, 'password'),
    'token': lambda page, _qtbot: press(page, 'token'),
    'login page': enter_answer,
}


@pytest.fixture
def page_of_somebody_else(page, workdir, fake_moodle):
    write_config(workdir, fake_moodle, token='tokenofsomebodyelse', userid=9)
    page.config.load()
    accept_http(page)
    return page


@pytest.mark.parametrize('log_in', LOGINS.values(), ids=LOGINS)
@pytest.mark.parametrize('tries_again', [True, False])
def test_a_login_waits_for_the_cookies_of_somebody_else(
    page_of_somebody_else, qtbot, workdir, fake_moodle, monkeypatch, log_in, tries_again
):
    page = page_of_somebody_else
    before = (workdir / 'config.json').read_bytes()
    successes, shown = [], []
    page.login_successful.connect(lambda: successes.append(True))

    def fail(*_):
        raise PermissionError(13, 'Permission denied', 'Cookies.txt')

    def answer(dialog):
        shown.append((dialog.accessibleName(), dialog.details.toPlainText()))
        shot(dialog, 'login-old-cookies')
        fake_moodle.requests.clear()
        if len(shown) == 2:
            failure.undo()
        return QDialog.DialogCode.Accepted if tries_again else QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, 'exec', answer)
    with pytest.MonkeyPatch.context() as failure:
        failure.setattr('moodle_dl.core.login.remove_cookies_of', fail)
        log_in(page, qtbot)
        qtbot.waitUntil(lambda: bool(shown) and not page._workers.is_running, timeout=WAIT_MS)
        let_qt_finish()

    assert [title for title, _ in shown] == ['You are not logged in yet'] * (2 if tries_again else 1)
    assert all('Cookies.txt' in details and not pieces_in(details, TOKEN) for _, details in shown)
    assert successes == [True] * tries_again
    # Nobody has to type or to open the browser once more.
    assert fake_moodle.requests == []
    assert page._views.currentIndex() == 0
    if tries_again:
        assert page.config.get_token() == TOKEN
    else:
        assert (workdir / 'config.json').read_bytes() == before
        assert page.login_btn.isEnabled()
        assert page.token_login_btn.isEnabled()
        assert page.sso_open_btn.isEnabled()
        assert (page.username_input.text(), page.password_input.text()) == ('student', PASSWORD)


def test_the_next_tab_leads_to_the_button(page, qtbot):
    press(page, 'password')
    wait_for_question(page, qtbot)

    # The icon with the explanation belongs to the field.
    qtbot.keyClick(page.url_input, Qt.Key.Key_Tab)

    assert page.window().focusWidget() is page.accept_http_btn


@pytest.mark.parametrize('font', ['normal', 'large'])
@pytest.mark.parametrize('kind', ['only-http', 'other-address'])
def test_german_question_is_in_sight(request, german, messages_are_followed_long, qtbot, fake_moodle, font, kind):
    if font == 'large':
        request.getfixturevalue('large_font')
    page = request.getfixturevalue('page')
    if kind == 'other-address':
        page.url_input.setText(fake_moodle.base_url.replace('127.0.0.1', 'localhost'))

    press(page, 'password')
    wait_for_question(page, qtbot)

    answer = page.accept_http_btn if kind == 'only-http' else page.use_address_btn
    controls = (page.url_input, page.address_status, answer)
    qtbot.waitUntil(lambda: all(is_in_sight(control) for control in controls), timeout=WAIT_MS)
    shot(page, f'login-{kind}-{font}')
    assert answer.text() == ('Ohne Verschlüsselung weiter' if kind == 'only-http' else 'Diese Adresse verwenden')
    assert cut_off_texts(page) + pages_that_scroll_sideways(page) == []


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
    'config': ('moodle_dl.config.replace_private_file', 'config.json'),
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
        shot(dialog, 'logout-failed')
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
        assert logged_in.login_page.logged_out_message.text() == 'You are logged out.'
    else:
        assert saved == before
    let_qt_finish()
