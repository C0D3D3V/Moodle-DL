"""The login page of the GUI. The real browser is in test_web_login_in_the_browser.py."""

import logging
import re

import pytest

pytest.importorskip('PySide6')

from moodle_dl.config import ConfigHelper  # noqa: E402
from moodle_dl.gui.pages import login_page  # noqa: E402
from moodle_dl.gui.pages.login_page import LoginPage  # noqa: E402
from tests.conftest import make_opts  # noqa: E402
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN  # noqa: E402
from tests.fake_web_login import PUBLIC_CONFIG, make_answer  # noqa: E402
from tests.gui.fake_browser import FakeWebLoginView  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot  # noqa: E402

pytestmark = pytest.mark.gui

PASSWORD = 'correct-horse-battery'
LENGTH_OF_A_PIECE = 8


def pieces_in(text: str, *secrets: str) -> set[str]:
    pieces = {
        secret[start : start + LENGTH_OF_A_PIECE]
        for secret in secrets
        for start in range(len(secret) - LENGTH_OF_A_PIECE + 1)
    }
    return {piece for piece in pieces if piece in text}


@pytest.fixture
def page(qtbot, workdir, fake_moodle, caplog, monkeypatch):
    # caplog shows the lines before the registered secrets are replaced.
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(login_page, 'WebLoginView', FakeWebLoginView)
    opts = make_opts(workdir)
    new_page = LoginPage(ConfigHelper(opts), opts)
    qtbot.addWidget(new_page)
    new_page.resize(800, 600)
    new_page.show()
    new_page.url_input.setText(fake_moodle.base_url)
    new_page.login_methods['sso'].radio.click()
    return new_page


@pytest.fixture
def browser(page, qtbot):
    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page._web_view is not None, timeout=WAIT_MS)
    return page._web_view


def answer_for(web_login) -> str:
    passport = re.search('passport=([0-9a-f]+)', web_login.start_address)[1]
    return make_answer(web_login.site.url_base.rstrip('/'), passport, TOKEN, PRIVATE_TOKEN)


def test_the_answer_of_the_browser_is_saved_and_not_logged(page, browser, qtbot, caplog):
    answer = answer_for(browser.web_login)
    assert browser.is_open
    assert page._views.currentIndex() == 1

    with qtbot.waitSignal(page.login_successful, timeout=WAIT_MS):
        browser.answer_received.emit(answer)

    assert (page.config.get_token(), page.config.get_privatetoken()) == (TOKEN, PRIVATE_TOKEN)
    assert page._views.currentIndex() == 0
    assert page._web_view is None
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

    page.sso_back_btn.click()

    assert page._views.currentIndex() == 0
    assert not browser.is_open
    with pytest.raises(ValueError, match='another login'):
        web_login.read_answer(answer_for(web_login))


def test_each_opening_is_a_new_login(page, browser, qtbot):
    first = browser.web_login
    page.sso_back_btn.click()

    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page._web_view is not None, timeout=WAIT_MS)

    assert page._web_view.web_login.start_address != first.start_address


def test_the_browser_says_what_happens(page, browser):
    shown = [page.browser_message.text()]
    browser.page_shown.emit()
    shown.append(page.browser_message.text())
    shot(page, 'login-web-page')
    browser.login_not_offered.emit()
    shown.append(page.browser_message.text())
    shot(page, 'login-web-page-not-offered')

    beginnings = ('The login page is loading', 'Log in on the page of your university', 'The page did not load')
    assert [text.startswith(start) for text, start in zip(shown, beginnings, strict=True)] == [True] * 3


def test_a_page_without_encryption_is_explained(page, browser):
    browser.unencrypted_page_refused.emit()

    assert page.browser_message.text().startswith('Moodle-DL stopped this login, because it would go on')
    assert page.sso_back_btn.isEnabled()
    shot(page, 'login-web-page-unencrypted')


@pytest.mark.parametrize('method', ['sso', 'normal'])
def test_a_moodle_that_leads_to_http_is_explained_in_the_language_of_the_user(
    page, german, qtbot, https_moodle, fake_moodle, method
):
    page.opts.skip_cert_verify = True
    for address in (PUBLIC_CONFIG, '/login/token.php'):
        https_moodle.web_login.redirects[address] = fake_moodle.base_url.rstrip('/') + address
    page.url_input.setText(https_moodle.base_url)
    page.username_input.setText('student')
    page.password_input.setText(PASSWORD)
    page.login_methods[method].radio.click()

    with qtbot.waitSignal(page.login_failed, timeout=WAIT_MS):
        page._on_return_pressed()

    message = page.sso_status if method == 'sso' else page.normal_status
    assert message.text().startswith('Moodle-DL hat diese Anmeldung gestoppt, weil sie ohne Verschl')
    assert fake_moodle.requests == []


def test_opening_twice_starts_one_login(page, qtbot, fake_moodle):
    page.sso_open_btn.click()
    page._on_return_pressed()
    qtbot.waitUntil(lambda: page._web_view is not None and not page._workers.is_running, timeout=WAIT_MS)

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
    qtbot.waitUntil(lambda: page._web_view is not None, timeout=WAIT_MS)

    assert page._web_view.accept_any_certificate is is_allowed


def test_without_the_browser_the_page_says_so(page, fake_moodle, monkeypatch):
    monkeypatch.setattr(login_page, 'WebLoginView', None)

    page.sso_open_btn.click()

    assert 'PySide6-WebEngine, which is not installed' in page.sso_status.text()
    assert fake_moodle.requests == []


def test_a_password_in_the_address_is_not_logged(page, browser, qtbot, caplog, fake_moodle):
    page.sso_back_btn.click()
    page.url_input.setText(fake_moodle.base_url.replace('://', f'://student:{PASSWORD}@'))

    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page._web_view is not None, timeout=WAIT_MS)
    let_qt_finish()

    passport = re.search('passport=([0-9a-f]+)', page._web_view.web_login.start_address)[1]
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


def test_address_without_a_scheme_can_have_another_address_in_its_query(page):
    page.url_input.setText('moodle.invalid/learn/?redirect=https://other.invalid')

    assert page._read_address().url_base == 'https://moodle.invalid/learn/'
