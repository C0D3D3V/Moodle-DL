"""The login page of the GUI. The real browser is in test_web_login_in_the_browser.py."""

import logging
import re

import pytest

pytest.importorskip('PySide6')

from PySide6.QtGui import QGuiApplication  # noqa: E402

from moodle_dl.config import ConfigHelper  # noqa: E402
from moodle_dl.gui.pages import login_in_built_in_browser  # noqa: E402
from moodle_dl.gui.pages.login_page import LoginPage  # noqa: E402
from tests.conftest import make_opts  # noqa: E402
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN  # noqa: E402
from tests.fake_web_login import make_answer  # noqa: E402
from tests.gui.fake_browser import FakeWebLoginView  # noqa: E402
from tests.gui.helpers import WAIT_MS, accept_http, answer_for, let_qt_finish, pieces_in, shot  # noqa: E402

pytestmark = pytest.mark.gui

PASSWORD = 'correct-horse-battery'


@pytest.fixture
def page(qtbot, workdir, fake_moodle, caplog, monkeypatch):
    # caplog shows the lines before the registered secrets are replaced.
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(login_in_built_in_browser, 'WebLoginView', FakeWebLoginView)
    opts = make_opts(workdir)
    new_page = LoginPage(ConfigHelper(opts), opts)
    qtbot.addWidget(new_page)
    new_page.resize(800, 600)
    new_page.show()
    new_page.url_input.setText(fake_moodle.base_url)
    accept_http(new_page)
    new_page.login_methods['sso'].radio.click()
    return new_page


@pytest.fixture
def browser(page, qtbot):
    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page.built_in_browser.web_view is not None, timeout=WAIT_MS)
    return page.built_in_browser.web_view


def test_the_answer_of_the_browser_is_saved_and_not_logged(page, browser, qtbot, caplog):
    answer = answer_for(browser.web_login)
    assert browser.is_open
    assert page._views.currentIndex() == 1

    with qtbot.waitSignal(page.login_successful, timeout=WAIT_MS):
        browser.answer_received.emit(answer)

    assert (page.config.get_token(), page.config.get_privatetoken()) == (TOKEN, PRIVATE_TOKEN)
    assert page._views.currentIndex() == 0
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

    assert page.sso_status.text() == f'The login did not work: {message}'
    assert page._views.currentIndex() == 0
    assert page.sso_open_btn.isEnabled()
    with pytest.raises(ValueError, match='Not yet configured'):
        page.config.get_token()
    assert pieces_in(caplog.text + page.sso_status.text(), TOKEN, PRIVATE_TOKEN, answer.partition('=')[2]) == set()


def test_after_back_the_answer_of_the_old_browser_is_worth_nothing(page, browser, qtbot):
    web_login = browser.web_login

    page.built_in_browser.back_btn.click()

    assert page._views.currentIndex() == 0
    assert not browser.is_open
    with pytest.raises(ValueError, match='another login'):
        web_login.read_answer(answer_for(web_login))


def test_each_opening_is_a_new_login(page, browser, qtbot):
    first = browser.web_login
    page.built_in_browser.back_btn.click()

    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page.built_in_browser.web_view is not None, timeout=WAIT_MS)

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

    assert page._views.currentIndex() == 0
    assert page.login_methods['normal'].radio.isChecked()
    assert page.window().focusWidget() is page.username_input
    assert not browser.is_open


def test_the_text_for_the_support_names_the_moodle_but_no_password(page, qtbot, fake_moodle):
    page.url_input.setText(fake_moodle.base_url.replace('://', f'://student:{PASSWORD}@'))
    accept_http(page)
    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page.built_in_browser.web_view is not None, timeout=WAIT_MS)
    page.built_in_browser.web_view.only_password_can_help.emit()

    page.built_in_browser.support_btn.click()

    text = QGuiApplication.clipboard().text()
    assert f'our Moodle ({fake_moodle.base_url})' in text
    assert PASSWORD not in text
    assert page.built_in_browser.message.text() == 'Copied. Send it to the support of your university.'


def test_a_new_login_offers_the_normal_browser_again(page, browser, qtbot):
    browser.only_password_can_help.emit()
    page.built_in_browser.back_btn.click()

    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page.built_in_browser.web_view is not None, timeout=WAIT_MS)

    assert page.built_in_browser.normal_browser_btn.isVisible()
    assert not page.built_in_browser.password_btn.isVisible()


def test_a_page_without_encryption_is_explained(page, browser):
    browser.unencrypted_page_refused.emit()

    assert page.built_in_browser.message.text().startswith('Moodle-DL stopped this login, because it would go on')
    assert page.built_in_browser.message.level == 'warning'
    assert page.built_in_browser.back_btn.isEnabled()
    shot(page, 'login-web-page-unencrypted')


def test_going_on_without_encryption_counts_for_this_login_only(page, browser, qtbot):
    page._address_with_accepted_http = ''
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
    page.url_input.setText(https_moodle.base_url)
    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page.built_in_browser.web_view is not None, timeout=WAIT_MS)
    page.built_in_browser.web_view.unencrypted_page_refused.emit()
    page.built_in_browser.accept_http_btn.click()
    was_allowed = page.built_in_browser.web_view.web_login.may_be_unencrypted
    page.built_in_browser.back_btn.click()

    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page.built_in_browser.web_view is not None, timeout=WAIT_MS)

    assert was_allowed
    assert not page.built_in_browser.web_view.web_login.may_be_unencrypted


def test_the_focus_never_goes_to_the_button_that_gives_up_the_encryption(page, browser):
    page.built_in_browser.normal_browser_btn.setFocus()

    browser.unencrypted_page_refused.emit()

    assert page.window().focusWidget() is page.built_in_browser.back_btn


def test_opening_twice_starts_one_login(page, qtbot, fake_moodle):
    page.sso_open_btn.click()
    page._on_return_pressed()
    qtbot.waitUntil(
        lambda: page.built_in_browser.web_view is not None and not page._workers.is_running, timeout=WAIT_MS
    )

    assert len(fake_moodle.requests) == 1


def test_an_address_without_a_moodle_is_named_before_the_browser_opens(page, qtbot, fake_moodle):
    fake_moodle.web_login.public_config_answer = []

    with qtbot.waitSignal(page.login_failed, timeout=WAIT_MS):
        page.sso_open_btn.click()

    assert page.sso_status.text().startswith('This address does not answer like a Moodle that allows apps.')
    assert page._views.currentIndex() == 0
    assert page.sso_open_btn.isEnabled()
    assert all(card.isEnabled() for card in page.login_methods.values())
    shot(page, 'login-sso-no-moodle')


@pytest.mark.parametrize('is_allowed', [False, True])
def test_certificates_are_ignored_only_if_the_user_asked_for_it(page, qtbot, is_allowed):
    page.opts.skip_cert_verify = is_allowed

    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page.built_in_browser.web_view is not None, timeout=WAIT_MS)

    assert page.built_in_browser.web_view.accept_any_certificate is is_allowed


def test_a_password_in_the_address_is_not_logged(page, browser, qtbot, caplog, fake_moodle):
    page.built_in_browser.back_btn.click()
    page.url_input.setText(fake_moodle.base_url.replace('://', f'://student:{PASSWORD}@'))
    accept_http(page)

    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page.built_in_browser.web_view is not None, timeout=WAIT_MS)
    let_qt_finish()

    passport = re.search('passport=([0-9a-f]+)', page.built_in_browser.web_view.web_login.start_address)[1]
    assert pieces_in(caplog.text, passport, PASSWORD) == set()


ANSWER = make_answer('https://moodle.invalid', 'x', TOKEN, PRIVATE_TOKEN)


@pytest.mark.parametrize('pasted', [ANSWER, ANSWER.partition('=')[2], TOKEN, PRIVATE_TOKEN])
@pytest.mark.parametrize('method', ['sso', 'normal'])
def test_answer_in_the_address_field_is_neither_logged_nor_shown(page, qtbot, caplog, pasted, method):
    page.url_input.setText(pasted)
    page.username_input.setText('student')
    page.password_input.setText(PASSWORD)
    page.login_methods[method].radio.click()

    page._on_return_pressed()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    assert page.address_status.text() == 'This is not an address of a Moodle. Copy it from your browser.'
    assert pieces_in(caplog.text, TOKEN, PRIVATE_TOKEN, ANSWER.partition('=')[2]) == set()
