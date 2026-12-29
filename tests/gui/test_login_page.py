"""The login page of the GUI. The real browser is in test_web_login_in_the_browser.py."""

import re

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from moodle_dl.core.login_ways import LoginWay  # noqa: E402
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN  # noqa: E402
from tests.fake_web_login import make_answer  # noqa: E402
from tests.gui.helpers import (  # noqa: E402
    WAIT_MS,
    answer_for,
    let_qt_finish,
    open_built_in_browser,
    open_ways,
    pieces_in,
    shot,
    wait_for_the_login,
)

pytestmark = pytest.mark.gui

PASSWORD = 'correct-horse-battery'


@pytest.fixture
def page(login_page, qtbot, fake_moodle):
    open_ways(login_page, qtbot, fake_moodle.base_url)
    return login_page


@pytest.fixture
def browser(page, qtbot):
    return open_built_in_browser(page, qtbot)


def shows_the_ways(page) -> bool:
    return page._views.currentWidget() is page.ways_step


def login_page_btn(page):
    return page.ways_step.button_of(LoginWay.LOGIN_PAGE)


def test_the_answer_of_the_browser_is_saved_and_not_logged(page, browser, qtbot, caplog):
    answer = answer_for(browser.web_login)
    assert browser.is_open
    assert page._views.currentWidget() is page.built_in_browser

    with qtbot.waitSignal(page.login_successful, timeout=WAIT_MS):
        browser.answer_received.emit(answer)

    assert (page.config.get_token(), page.config.get_privatetoken()) == (TOKEN, PRIVATE_TOKEN)
    assert page._views.currentWidget() is page.address_step
    assert page.built_in_browser.web_view is None
    assert pieces_in(caplog.text, TOKEN, PRIVATE_TOKEN, answer.partition('=')[2]) == set()


BAD_ANSWERS = {
    'cut off': (lambda answer: answer[:-8], 'The answer of the Moodle is not complete. Open the login page again.'),
    'of another login': (
        lambda answer: make_answer('https://moodle.invalid', 'other', TOKEN, PRIVATE_TOKEN),
        'The answer belongs to another login. Open the login page again.',
    ),
}


@pytest.mark.parametrize(('change', 'message'), BAD_ANSWERS.values(), ids=BAD_ANSWERS)
def test_a_bad_answer_is_neither_saved_nor_logged_nor_shown(page, browser, qtbot, caplog, change, message):
    answer = change(answer_for(browser.web_login))

    with qtbot.waitSignal(page.login_failed, timeout=WAIT_MS):
        browser.answer_received.emit(answer)

    assert page.ways_step.message_of(login_page_btn(page)).text() == f'The login did not work: {message}'
    assert shows_the_ways(page)
    assert login_page_btn(page).isEnabled()
    with pytest.raises(ValueError, match='Not yet configured'):
        page.config.get_token()
    assert (
        pieces_in(
            caplog.text + page.ways_step.message_of(login_page_btn(page)).text(),
            TOKEN,
            PRIVATE_TOKEN,
            answer.partition('=')[2],
        )
        == set()
    )


def test_after_back_the_answer_of_the_old_browser_is_worth_nothing(page, browser, qtbot):
    web_login = browser.web_login

    page.built_in_browser.back_btn.click()

    assert shows_the_ways(page)
    assert not browser.is_open
    with pytest.raises(ValueError, match='another login'):
        web_login.read_answer(answer_for(web_login))


def test_each_opening_is_a_new_login(page, browser, qtbot):
    first = browser.web_login
    page.built_in_browser.back_btn.click()

    open_built_in_browser(page, qtbot)

    assert page.built_in_browser.web_view.web_login.start_address != first.start_address


@pytest.mark.parametrize(
    ('signal', 'beginning', 'offered'),
    [
        (None, 'The login page is loading', 'use_normal_browser'),
        ('page_shown', 'Log in on the page of your university', 'use_normal_browser'),
        ('google_shown', 'Google often refuses', 'use_normal_browser'),
        ('login_not_offered', 'The page did not load', 'use_normal_browser'),
        ('only_password_can_help', 'This Moodle does not let Moodle-DL in', 'use_password'),
    ],
)
def test_the_browser_says_what_happens_and_offers_the_next_step(page, browser, signal, beginning, offered):
    if signal:
        getattr(browser, signal).emit()

    window = page.built_in_browser
    assert window.message.text().startswith(beginning)
    ways = (window.normal_browser_btn, window.password_btn)
    assert [way.objectName() for way in ways if way.isVisible()] == [offered]
    assert (window.normal_browser_btn.property('kind') == 'primary') is (signal == 'google_shown')
    shot(page, f'login-web-page-{signal}')


def test_the_button_is_no_longer_advised_after_the_page_of_google(page, browser):
    browser.google_shown.emit()
    browser.page_shown.emit()

    assert page.built_in_browser.normal_browser_btn.property('kind') != 'primary'


def test_the_focus_follows_the_button_that_takes_the_place_of_another_one(page, browser):
    page.built_in_browser.normal_browser_btn.setFocus()

    browser.only_password_can_help.emit()

    assert page.window().focusWidget() is page.built_in_browser.password_btn


def test_the_way_to_user_name_and_password_leads_into_the_field(page, browser):
    browser.only_password_can_help.emit()

    page.built_in_browser.password_btn.click()

    assert shows_the_ways(page)
    assert page.window().focusWidget() is page.ways_step.username_input
    assert not browser.is_open


def test_the_text_for_the_support_names_the_moodle_but_no_password(page, qtbot, fake_moodle):
    open_ways(page, qtbot, fake_moodle.base_url.replace('://', f'://student:{PASSWORD}@'))
    open_built_in_browser(page, qtbot)
    page.built_in_browser.web_view.only_password_can_help.emit()

    page.built_in_browser.support_btn.click()

    text = QGuiApplication.clipboard().text()
    assert f'our Moodle ({fake_moodle.base_url})' in text
    assert PASSWORD not in text
    assert page.built_in_browser.message.text() == 'Copied. Send it to the support of your university.'


def test_a_new_login_offers_the_normal_browser_again(page, browser, qtbot):
    browser.only_password_can_help.emit()
    page.built_in_browser.back_btn.click()

    open_built_in_browser(page, qtbot)

    assert page.built_in_browser.normal_browser_btn.isVisible()
    assert not page.built_in_browser.password_btn.isVisible()


def test_a_page_without_encryption_is_explained(page, browser):
    browser.unencrypted_page_refused.emit()

    assert page.built_in_browser.message.text().startswith('Moodle-DL stopped this login, because it would go on')
    assert page.built_in_browser.message.level == 'warning'
    assert page.built_in_browser.back_btn.isEnabled()
    shot(page, 'login-web-page-unencrypted')


def test_going_on_without_encryption_counts_for_this_login_only(page, browser, qtbot):
    browser.web_login.may_be_unencrypted = False
    first_address = browser.web_login.start_address
    browser.unencrypted_page_refused.emit()
    window = page.built_in_browser
    ways = [way for way in (window.normal_browser_btn, window.accept_http_btn, window.password_btn) if way.isVisible()]

    window.accept_http_btn.click()

    assert ways == [window.accept_http_btn]
    assert window.web_view.is_open
    assert window.web_view.web_login.may_be_unencrypted
    assert window.web_view.web_login.start_address != first_address
    assert window.normal_browser_btn.isVisible()
    assert not window.accept_http_btn.isVisible()


def test_the_next_login_asks_about_the_encryption_again(page, browser, qtbot, https_moodle):
    page.opts.skip_cert_verify = True
    page.built_in_browser.back_btn.click()
    open_ways(page, qtbot, https_moodle.base_url, accepts_http=False)
    open_built_in_browser(page, qtbot)
    page.built_in_browser.web_view.unencrypted_page_refused.emit()
    page.built_in_browser.accept_http_btn.click()
    was_allowed = page.built_in_browser.web_view.web_login.may_be_unencrypted
    page.built_in_browser.back_btn.click()

    open_built_in_browser(page, qtbot)

    assert was_allowed
    assert not page.built_in_browser.web_view.web_login.may_be_unencrypted


def test_the_focus_never_goes_to_the_button_that_gives_up_the_encryption(page, browser):
    page.built_in_browser.normal_browser_btn.setFocus()

    browser.unencrypted_page_refused.emit()

    assert page.window().focusWidget() is page.built_in_browser.back_btn


def test_opening_twice_starts_one_login(page, qtbot, monkeypatch):
    opened = []
    monkeypatch.setattr(page.built_in_browser, 'open', lambda *_: opened.append(1))
    login_page_btn(page).click()

    login_page_btn(page).click()
    wait_for_the_login(page, qtbot)

    assert opened == [1]


@pytest.mark.parametrize('is_allowed', [False, True])
def test_certificates_are_ignored_only_if_the_user_asked_for_it(page, qtbot, is_allowed):
    page.opts.skip_cert_verify = is_allowed

    open_built_in_browser(page, qtbot)

    assert page.built_in_browser.web_view.accept_any_certificate is is_allowed


def test_a_password_in_the_address_is_not_logged(page, qtbot, caplog, fake_moodle):
    open_ways(page, qtbot, fake_moodle.base_url.replace('://', f'://student:{PASSWORD}@'))

    open_built_in_browser(page, qtbot)
    let_qt_finish()

    passport = re.search('passport=([0-9a-f]+)', page.built_in_browser.web_view.web_login.start_address)[1]
    assert pieces_in(caplog.text, passport, PASSWORD) == set()


ANSWER = make_answer('https://moodle.invalid', 'x', TOKEN, PRIVATE_TOKEN)


KEY = 'This is a key to your account and not an address. Show it to nobody. Enter the address of your Moodle here.'


@pytest.mark.parametrize('pasted', [ANSWER, ANSWER.partition('=')[2], TOKEN, PRIVATE_TOKEN])
def test_a_key_in_the_address_field_is_neither_sent_nor_logged_nor_repeated(login_page, qtbot, caplog, pasted):
    step = login_page.address_step
    step.url_input.setText(pasted)

    qtbot.keyClick(step.url_input, Qt.Key.Key_Return)

    assert not login_page._workers.is_running
    assert (step.message.text(), step.message.level) == (KEY, 'error')
    assert step.url_input.selectedText() == pasted
    assert pieces_in(caplog.text, TOKEN, PRIVATE_TOKEN, ANSWER.partition('=')[2]) == set()
