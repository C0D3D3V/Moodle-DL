"""The login with the browser of the system: its steps in the window, and what happens to the link that is pasted."""

import logging

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QLabel, QPushButton  # noqa: E402

from moodle_dl.config import ConfigHelper  # noqa: E402
from moodle_dl.gui import workers  # noqa: E402
from moodle_dl.gui.browser_check import BrowserFault  # noqa: E402
from moodle_dl.gui.pages import login_in_built_in_browser, login_in_normal_browser  # noqa: E402
from moodle_dl.gui.pages.login_page import LoginPage  # noqa: E402
from moodle_dl.gui.widgets.info import InfoButton  # noqa: E402
from tests.conftest import make_opts  # noqa: E402
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN  # noqa: E402
from tests.gui.fake_browser import FakeWebLoginView  # noqa: E402
from tests.gui.helpers import WAIT_MS, accept_http, answer_for, pieces_in, shot  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, is_in_sight, pages_that_scroll_sideways  # noqa: E402

pytestmark = pytest.mark.gui

# Of a Moodle that nobody has changed, and of one that leads to a browser
TYPES = (1, 2)


@pytest.fixture
def opened_addresses(monkeypatch):
    addresses = []
    monkeypatch.setattr(login_in_normal_browser, 'open_link', lambda address: addresses.append(address) or True)
    return addresses


@pytest.fixture
def page(qtbot, workdir, fake_moodle, caplog, monkeypatch, opened_addresses):
    # caplog shows the lines before the registered secrets are replaced.
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(login_in_built_in_browser, 'WebLoginView', FakeWebLoginView)
    opts = make_opts(workdir)
    new_page = LoginPage(ConfigHelper(opts), opts)
    qtbot.addWidget(new_page)
    new_page.resize(800, 600)
    new_page.show()
    new_page.activateWindow()
    new_page.url_input.setText(fake_moodle.base_url)
    accept_http(new_page)
    new_page.login_methods['sso'].radio.click()
    yield new_page
    QGuiApplication.clipboard().clear()


@pytest.fixture
def open_steps(page, qtbot):
    def open_them(button=None):
        (button or page.normal_browser_btn).click()
        qtbot.waitUntil(lambda: page.normal_browser is not None and not page._workers.is_running, timeout=WAIT_MS)
        return page.normal_browser

    return open_them


def titles_of_steps(steps) -> list[str]:
    return [label.text() for label in steps.findChildren(QLabel) if label.text()[:2] in ('1.', '2.', '3.', '4.')]


def enter(steps, page, qtbot, link: str) -> None:
    steps.link_input.setText(link)
    steps.login_btn.click()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)


@pytest.mark.parametrize('type_of_login', TYPES)
def test_each_button_opens_its_page(open_steps, fake_moodle, opened_addresses, type_of_login):
    fake_moodle.web_login.type_of_login = type_of_login
    steps = open_steps()

    for button in steps._open_buttons:
        button.click()

    login = steps.web_login
    expected = [login.start_address, login.login_address] if type_of_login == 1 else [login.start_address]
    assert opened_addresses == expected
    assert len(titles_of_steps(steps)) == (4 if type_of_login == 1 else 3)
    assert steps.window().focusWidget() is steps._open_buttons[0]


def test_only_a_moodle_that_can_fail_says_what_to_do_without_a_link(open_steps, fake_moodle, page):
    seen = {}
    for type_of_login in TYPES:
        fake_moodle.web_login.type_of_login = type_of_login
        steps = open_steps()
        steps.findChild(InfoButton).click()
        texts = [label.text() for label in steps.findChildren(QLabel)]
        texts += [button.text() for button in steps.findChildren(QPushButton)]
        seen[type_of_login] = ' '.join(texts)
        steps.back_btn.click()

    only_there = (
        'No link appears? Then read on',
        'a second code after the password',
        'No link?',
        'Log in with user name and password',
        'Copy a text for the support',
    )
    assert [text for text in only_there if text not in seen[1]] == []
    assert [text for text in only_there if text in seen[2]] == []
    assert 'your Moodle does not offer this way' in seen[2]


def test_without_a_link_the_window_leads_to_user_name_and_password(page, open_steps):
    steps = open_steps()

    steps.password_btn.click()

    assert page.normal_browser is None
    assert page.login_methods['normal'].radio.isChecked()
    assert page.window().focusWidget() is page.username_input


@pytest.mark.parametrize('font', ['normal', 'large'])
def test_without_a_link_the_window_has_a_text_for_the_support(
    request, german, messages_are_followed_long, qtbot, fake_moodle, font
):
    if font == 'large':
        request.getfixturevalue('large_font')
    page, steps = request.getfixturevalue('page'), request.getfixturevalue('open_steps')()
    support_btn = steps.findChild(QPushButton, 'copy_text_for_support')
    support_btn.setFocus()

    support_btn.click()

    assert f'unser Moodle ({fake_moodle.base_url})' in QGuiApplication.clipboard().text()
    assert steps._support_message.text().startswith('Kopiert. Schicke ihn an den Support')
    assert page.window().focusWidget() is support_btn
    qtbot.waitUntil(lambda: is_in_sight(steps._support_message), timeout=WAIT_MS)
    shot(page, f'normal-browser-no-link-{font}')


def test_only_the_last_copy_says_that_it_was_copied(page, open_steps):
    steps = open_steps()
    copy_text = steps.findChild(QPushButton, 'copy_text_for_support')
    copy_address = steps.findChild(QPushButton, 'copy_address_of_moodle')
    shown = []

    for copy_btn in (copy_text, copy_address, copy_text):
        copy_btn.click()
        shown.append((steps._support_message.isVisible(), steps.status.isVisible()))

    assert shown == [(True, False), (False, True), (True, False)]


def test_an_error_stays_after_the_text_for_the_support_was_copied(page, open_steps):
    steps = open_steps()
    steps.login_btn.click()

    steps.findChild(QPushButton, 'copy_text_for_support').click()

    assert steps.status.text() == 'Paste the copied link first.'


@pytest.mark.parametrize('disguise', ['{}', '  {}\n', '{}/', '{}#', 'broken'])
def test_the_pasted_link_is_saved_and_never_logged(page, open_steps, qtbot, caplog, disguise):
    steps = open_steps()
    link = answer_for(steps.web_login)
    copied = f'{link[:30]}\n{link[30:]}' if disguise == 'broken' else disguise.format(link)
    QGuiApplication.clipboard().setText(copied)

    steps.paste_btn.click()
    is_next_step_in_focus = page.window().focusWidget() is steps.login_btn
    with qtbot.waitSignal(page.login_successful, timeout=WAIT_MS):
        steps.login_btn.click()

    assert is_next_step_in_focus
    assert (page.config.get_token(), page.config.get_privatetoken()) == (TOKEN, PRIVATE_TOKEN)
    assert QGuiApplication.clipboard().text() == ''
    assert pieces_in(caplog.text, TOKEN, PRIVATE_TOKEN, link.partition('=')[2]) == set()
    assert page.normal_browser is None


def test_something_else_in_the_clipboard_stays(page, open_steps, qtbot):
    steps = open_steps()
    steps.link_input.setText(answer_for(steps.web_login))
    QGuiApplication.clipboard().setText('a shopping list')

    with qtbot.waitSignal(page.login_successful, timeout=WAIT_MS):
        qtbot.keyClick(steps.link_input, Qt.Key.Key_Return)

    assert QGuiApplication.clipboard().text() == 'a shopping list'


NO_LINK = ('https://moodle.invalid/login/index.php', 'This is not the right link', 'copied_link')
BAD_LINKS = {
    'nothing': (lambda _link: '', 'Paste the copied link first.', 'copied_link'),
    'address of the page': (lambda _link: NO_LINK[0], NO_LINK[1], NO_LINK[2]),
    'cut off': (lambda link: link[:-8], 'The link is not complete.', 'copied_link'),
}


@pytest.mark.parametrize(('change', 'message', 'focused'), BAD_LINKS.values(), ids=BAD_LINKS)
def test_a_bad_link_is_explained_and_can_be_replaced(page, open_steps, qtbot, caplog, change, message, focused):
    steps = open_steps()
    link = answer_for(steps.web_login)

    enter(steps, page, qtbot, change(link))

    assert steps.status.text().startswith(message)
    assert steps.status.level == 'error'
    assert page.window().focusWidget().objectName() == focused
    assert steps.link_input.selectedText() == change(link)
    assert pieces_in(caplog.text + steps.status.text(), TOKEN, PRIVATE_TOKEN, link.partition('=')[2]) == set()
    with qtbot.waitSignal(page.login_successful, timeout=WAIT_MS):
        enter(steps, page, qtbot, link)


def test_the_link_of_an_earlier_visit_is_refused_and_a_new_one_works(page, open_steps, qtbot):
    old_link = answer_for(open_steps().web_login)
    page.normal_browser.back_btn.click()
    steps = open_steps()
    refused_login = steps.web_login

    enter(steps, page, qtbot, old_link)

    assert steps.status.text().startswith('This link does not belong to this login.')
    assert steps.link_input.text() == ''
    assert not steps.link_input.isUndoAvailable()
    assert page.window().focusWidget() is steps._open_buttons[0]
    with pytest.raises(ValueError, match='Not yet configured'):
        page.config.get_token()
    assert steps.web_login.start_address != refused_login.start_address
    with qtbot.waitSignal(page.login_successful, timeout=WAIT_MS):
        enter(steps, page, qtbot, answer_for(steps.web_login))


def test_opening_the_page_twice_does_not_make_the_first_link_worthless(page, open_steps, qtbot):
    steps = open_steps()
    link = answer_for(steps.web_login)
    for _ in range(2):
        steps._open_buttons[0].click()

    with qtbot.waitSignal(page.login_successful, timeout=WAIT_MS):
        enter(steps, page, qtbot, link)


def test_enter_twice_is_one_login(page, open_steps, qtbot, monkeypatch):
    saved = []
    monkeypatch.setattr('moodle_dl.core.web_login.save_login', lambda *_: saved.append(1))
    steps = open_steps()
    steps.link_input.setText(answer_for(steps.web_login))

    with qtbot.waitSignal(page.login_successful, timeout=WAIT_MS):
        qtbot.keyClick(steps.link_input, Qt.Key.Key_Return)
        can_change = [
            *(
                control.isEnabled()
                for control in (steps.back_btn, steps.paste_btn, steps.login_btn, steps.password_btn)
            ),
            not steps.link_input.isReadOnly(),
        ]
        qtbot.keyClick(steps.link_input, Qt.Key.Key_Return)
        qtbot.keyClick(steps.link_input, Qt.Key.Key_Escape)

    assert can_change == [False] * 5
    assert saved == [1]


def test_a_failed_save_keeps_the_link(page, open_steps, qtbot, monkeypatch):
    def fail(*_):
        raise OSError('disk full')

    monkeypatch.setattr('moodle_dl.core.web_login.save_login', fail)
    steps = open_steps()
    link = answer_for(steps.web_login)

    enter(steps, page, qtbot, link)

    assert steps.status.text().startswith('The login did not work: ')
    assert steps.link_input.text() == link
    assert page.window().focusWidget() is steps.login_btn


def test_an_empty_clipboard_is_explained(page, open_steps):
    steps = open_steps()
    QGuiApplication.clipboard().clear()

    steps.paste_btn.click()

    assert steps.status.text().startswith('Nothing is copied yet.')
    assert page.window().focusWidget() is steps.link_input


def test_a_browser_that_does_not_open_leads_to_the_address(page, open_steps, monkeypatch):
    monkeypatch.setattr(login_in_normal_browser, 'open_link', lambda _address: False)
    steps = open_steps()
    QGuiApplication.clipboard().setText('a password')

    steps._open_buttons[1].click()
    copied = QGuiApplication.clipboard().text()
    message, focused = steps.status.text(), page.window().focusWidget()
    focused.click()

    assert message.startswith('Your browser did not open.')
    assert copied == 'a password'
    assert focused.accessibleName() == 'Copy address: Open the login page and log in'
    assert QGuiApplication.clipboard().text() == steps.web_login.login_address
    assert steps.status.text() == 'Copied. Open the address in your browser.'


def test_escape_closes_the_explanation_before_it_leaves(page, open_steps, qtbot):
    steps = open_steps()
    info = steps.findChild(InfoButton)
    info.click()
    steps.link_input.setFocus()

    qtbot.keyClick(steps.link_input, Qt.Key.Key_Escape)
    after_the_first = (info.is_open(), page.normal_browser is steps)
    qtbot.keyClick(steps.link_input, Qt.Key.Key_Escape)

    assert after_the_first == (False, True)
    assert page.normal_browser is None
    assert page.url_input.text() != ''
    assert page.window().focusWidget() is page.normal_browser_btn


FAULTS = {
    BrowserFault.DOES_NOT_START: 'the built-in browser does not start on this computer',
    BrowserFault.TOO_SLOW: 'the built-in browser takes too long to start at the moment',
    BrowserFault.NOT_INSTALLED: 'PySide6-WebEngine is not installed',
}


@pytest.mark.parametrize(('fault', 'message'), FAULTS.items(), ids=str)
def test_without_the_built_in_browser_the_click_leads_to_the_normal_one(page, open_steps, monkeypatch, fault, message):
    async def find_fault():
        return fault

    monkeypatch.setattr(workers, 'find_browser_fault', find_fault)

    steps = open_steps(page.sso_open_btn)

    assert message in steps.reason.text()
    assert steps.reason.isVisible()
    assert page.window().focusWidget() is steps._open_buttons[0]


def test_the_normal_browser_needs_no_check_of_the_built_in_one(page, open_steps, monkeypatch):
    async def must_not_run():
        raise AssertionError

    monkeypatch.setattr(workers, 'find_browser_fault', must_not_run)

    assert not open_steps().reason.isVisible()


@pytest.mark.parametrize('has_stopped', [False, True])
def test_the_built_in_browser_leads_to_the_normal_one(page, open_steps, qtbot, fake_moodle, has_stopped):
    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page.built_in_browser.web_view is not None, timeout=WAIT_MS)
    view = page.built_in_browser.web_view
    requests_before = len(fake_moodle.requests)

    if has_stopped:
        view.browser_stopped.emit()
    else:
        page.built_in_browser.normal_browser_btn.click()

    steps = page.normal_browser
    assert not view.is_open
    assert steps.reason.text().startswith('The built-in browser has stopped.' if has_stopped else '')
    assert steps.reason.isVisible() is has_stopped
    assert steps.web_login.start_address != view.web_login.start_address
    assert len(fake_moodle.requests) == requests_before
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    with qtbot.waitSignal(page.login_successful, timeout=WAIT_MS):
        enter(steps, page, qtbot, answer_for(steps.web_login))


@pytest.mark.parametrize('type_of_login', TYPES)
@pytest.mark.parametrize('font', ['normal', 'large'])
def test_german_steps_fit_into_a_small_window(
    request, german, messages_are_followed_long, monkeypatch, fake_moodle, qtbot, font, type_of_login
):
    if font == 'large':
        request.getfixturevalue('large_font')
    page, open_steps = request.getfixturevalue('page'), request.getfixturevalue('open_steps')

    async def find_fault():
        return BrowserFault.TOO_SLOW if type_of_login == 1 else BrowserFault.DOES_NOT_START

    monkeypatch.setattr(workers, 'find_browser_fault', find_fault)
    fake_moodle.web_login.type_of_login = type_of_login
    name = f'normal-browser-{type_of_login}-{font}'
    steps = open_steps(page.sso_open_btn)
    shot(page, name)
    problems = cut_off_texts(steps) + pages_that_scroll_sideways(steps)
    steps.findChild(InfoButton).click()
    shot(page, f'{name}-info')
    problems += cut_off_texts(steps) + pages_that_scroll_sideways(steps)
    steps.findChild(InfoButton).click()

    enter(steps, page, qtbot, NO_LINK[0])

    qtbot.waitUntil(lambda: is_in_sight(steps.status) and is_in_sight(steps.link_input), timeout=WAIT_MS)
    shot(page, f'{name}-error')
    assert problems + cut_off_texts(steps) + pages_that_scroll_sideways(steps) == []


@pytest.mark.parametrize('font', ['normal', 'large'])
@pytest.mark.parametrize('signal', ['page_shown', 'google_shown', 'login_not_offered', 'only_password_can_help'])
def test_german_buttons_and_messages_above_the_built_in_browser_fit(request, german, qtbot, font, signal):
    if font == 'large':
        request.getfixturevalue('large_font')
    page = request.getfixturevalue('page')
    page.sso_open_btn.click()
    qtbot.waitUntil(lambda: page.built_in_browser.web_view is not None, timeout=WAIT_MS)

    getattr(page.built_in_browser.web_view, signal).emit()

    shot(page, f'built-in-browser-{signal}-{font}')
    assert cut_off_texts(page.built_in_browser) == []
    assert all(
        page.rect().contains(button.rect().translated(button.mapTo(page, button.rect().topLeft())))
        for button in page.built_in_browser.findChildren(QPushButton)
        if button.isVisible()
    )
