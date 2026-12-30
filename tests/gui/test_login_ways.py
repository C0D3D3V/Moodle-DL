"""The two steps of the login page: the check of the address, and the ways that a Moodle offers."""

import threading

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QEvent, QObject, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QLineEdit, QPushButton, QWidget  # noqa: E402
from werkzeug import Response  # noqa: E402

from moodle_dl.core.login_ways import LoginWay  # noqa: E402
from moodle_dl.core.site_check import SiteCheckError, SiteCheckKind  # noqa: E402
from moodle_dl.failures import ExpiredLoginError  # noqa: E402
from moodle_dl.gui import login_workers  # noqa: E402
from moodle_dl.gui.pages import login_page as login_page_module  # noqa: E402
from moodle_dl.gui.pages import login_ways  # noqa: E402
from moodle_dl.gui.widgets.adaptive import TextLabel  # noqa: E402
from tests.conftest import write_config  # noqa: E402
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN  # noqa: E402
from tests.fake_web_login import PUBLIC_CONFIG  # noqa: E402
from tests.gui.helpers import (  # noqa: E402
    WAIT_MS,
    choose_way,
    enter_password,
    let_qt_finish,
    open_ways,
    shot,
    wait_for_the_login,
)
from tests.gui.layout_checks import cut_off_texts, description, is_in_sight, pages_that_scroll_sideways  # noqa: E402
from tests.gui.test_accessibility import problems_of, tab_order  # noqa: E402

pytestmark = pytest.mark.gui

ASK_FOR_THE_SETTINGS = f'GET {PUBLIC_CONFIG}'


def focused(page) -> str:
    return page.window().focusWidget().objectName()


def fields_and_buttons(step) -> list[str]:
    "What is shown, from top to bottom"
    shown = [
        control
        for kind in (QLineEdit, QPushButton)
        for control in step.findChildren(kind)
        if control.isVisibleTo(step) and control.objectName()
    ]
    places = {control: control.mapTo(step, control.rect().topLeft()) for control in shown}
    return [control.objectName() for control in sorted(shown, key=lambda control: places[control].toTuple()[::-1])]


def filled_buttons(step) -> list[str]:
    return [
        control.objectName()
        for control in step.findChildren(QPushButton)
        if control.isVisibleTo(step) and control.property('kind') == 'primary'
    ]


# --- Which ways, and in which order ---


PASSWORD = ['username', 'password', 'log_in']
LOGIN_PAGE = ['open_login_page', 'open_normal_browser']
PROVIDERS = ('Microsoft', 'Nordhaven', 'GitLab', 'Orcid', 'DFN')
NO_FORM = {'showloginform': 0}
# What the Moodle says, the ways on the page, and the button that is filled
MOODLES = {
    'form': ({}, PASSWORD, ['log_in']),
    'browser': ({'typeoflogin': 2, 'providers': PROVIDERS}, LOGIN_PAGE, ['open_login_page']),
    'embedded-browser': ({'typeoflogin': 3}, LOGIN_PAGE, ['open_login_page']),
    'shibboleth': (NO_FORM | {'has_shibboleth': True}, LOGIN_PAGE, ['open_login_page']),
    'shibboleth-and-provider': (
        NO_FORM | {'has_shibboleth': True, 'providers': PROVIDERS[:1]},
        LOGIN_PAGE,
        ['open_login_page'],
    ),
    'nothing': (NO_FORM, LOGIN_PAGE, ['open_login_page']),
    'one-provider': (NO_FORM | {'providers': PROVIDERS[:1]}, ['provider_1'], ['provider_1']),
    'five-providers': (NO_FORM | {'providers': PROVIDERS}, [f'provider_{number}' for number in range(1, 6)], []),
    'provider-and-form': ({'providers': PROVIDERS[:1]}, ['provider_1', *PASSWORD], ['log_in']),
    'shibboleth-and-form': (
        {'has_shibboleth': True, 'providers': PROVIDERS[:1]},
        [*LOGIN_PAGE, *PASSWORD],
        ['log_in'],
    ),
}
ROWS_OF_OTHER_WAYS = {
    'open_login_page': 'other_way_login_page',
    'open_normal_browser': 'other_way_normal_browser',
    'username': 'other_way_password',
    'no way': 'other_way_token',
}


@pytest.mark.parametrize(('settings', 'ways', 'filled'), MOODLES.values(), ids=MOODLES)
def test_each_moodle_shows_its_ways_and_all_others_below(login_page, qtbot, fake_moodle, settings, ways, filled):
    fake_moodle.web_login.offer(**settings)

    open_ways(login_page, qtbot, fake_moodle.base_url)
    let_qt_finish()
    step = login_page.ways_step
    is_first_way_ready = focused(login_page) == ways[0]
    at_first = fields_and_buttons(step), filled_buttons(step)
    step.others_btn.click()
    let_qt_finish()
    opened = fields_and_buttons(step)

    rows = [row for way, row in ROWS_OF_OTHER_WAYS.items() if way not in ways]
    assert at_first == (['other_address', *ways, 'other_ways'], filled)
    assert is_first_way_ready
    assert opened == ['other_address', *ways, 'other_ways', *rows]
    assert tab_order(login_page, step.other_address_btn, qtbot) == opened
    assert [request for request in fake_moodle.requests if PUBLIC_CONFIG not in request] == []


def test_a_moodle_that_hides_its_ways_shows_all_of_them(login_page, qtbot, https_moodle):
    https_moodle.web_login.public_config_answer = Response('Forbidden', 403)

    login_page.opts.skip_cert_verify = True
    open_ways(login_page, qtbot, https_moodle.base_url, accepts_http=False)
    let_qt_finish()

    step = login_page.ways_step
    rows = ['other_way_login_page', 'other_way_normal_browser', 'other_way_token']
    assert fields_and_buttons(step) == ['other_address', *PASSWORD, 'other_ways', *rows]
    assert filled_buttons(step) == ['log_in']
    assert 'This Moodle does not say how you can log in. Try what you do in the browser.' in texts_of(step)
    assert [call for call in https_moodle.calls if call.get('wstoken')] == []
    assert not any('token.php' in request for request in https_moodle.requests)


@pytest.mark.parametrize('moodle', [name for name, (_, ways, _) in MOODLES.items() if 'username' not in ways])
def test_the_hidden_fields_take_the_place_of_the_other_ways(login_page, qtbot, fake_moodle, moodle):
    fake_moodle.web_login.offer(**MOODLES[moodle][0])
    open_ways(login_page, qtbot, fake_moodle.base_url)
    step = login_page.ways_step

    choose_way(login_page, LoginWay.PASSWORD)
    let_qt_finish()
    opened = fields_and_buttons(step), filled_buttons(step), focused(login_page)
    step.others_btn.click()

    assert opened == (
        ['other_address', *MOODLES[moodle][1], 'other_ways', *PASSWORD],
        ['log_in'],
        'username',
    )
    assert (fields_and_buttons(step)[-1], filled_buttons(step)) == ('other_ways', MOODLES[moodle][2])


def test_the_page_says_which_moodle_was_found_and_whether_the_other_ways_are_open(
    login_page, qtbot, fake_moodle, monkeypatch
):
    said = []
    monkeypatch.setattr(login_ways, 'announce', lambda _widget, text: said.append(text))

    open_ways(login_page, qtbot, fake_moodle.base_url.replace('127.0.0.1', 'localhost'))
    step = login_page.ways_step
    names = [step.others_btn.accessibleName()]
    step.others_btn.click()
    names.append(step.others_btn.accessibleName())
    step.others_btn.click()

    assert said[0] == f'Found: Fake Moodle, {fake_moodle.domain}. {step.address_warning.text()}'
    assert 'another address' in said[0]
    assert said[1:] == ['Opened', 'Closed']
    assert names == ['Other ways to log in, closed', 'Other ways to log in, open']


@pytest.fixture
def windows_that_opened(qapp):
    "Qt shows a widget without a parent as a window, which takes the focus away."

    class Watcher(QObject):
        opened = []

        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
                self.opened.append(description(watched))
            return False

    watcher = Watcher()
    qapp.installEventFilter(watcher)
    yield watcher.opened
    qapp.removeEventFilter(watcher)


@pytest.mark.parametrize('is_blocked', [False, True])
@pytest.mark.parametrize('is_again', [False, True])
def test_the_page_opens_no_window_of_its_own(
    login_page, qtbot, workdir, https_moodle, windows_that_opened, is_again, is_blocked
):
    login_page.opts.skip_cert_verify = True
    https_moodle.web_login.offer(('Microsoft',), forgottenpasswordurl=f'{https_moodle.base_url}forgot')
    if is_blocked:
        https_moodle.web_login.public_config_answer = Response('Forbidden', 403)
    if is_again:
        write_config(workdir, https_moodle, use_http=False)
        login_page.log_in_again(ExpiredLoginError())
        wait_for_the_login(login_page, qtbot)

    open_ways(login_page, qtbot, https_moodle.base_url, accepts_http=False)
    choose_way(login_page, LoginWay.TOKEN)

    assert windows_that_opened == []


# --- Names that somebody else has chosen ---


def texts_of(top) -> list[str]:
    return [label.text() for label in top.findChildren(TextLabel) if label.isVisibleTo(top)]


HOSTILE = {
    'html': ('<b>Uni</b> &lt;img src="x"&gt; & <i>Co</i>', 'Uni <img src="x"> & Co'),
    'long': ('W' * 500, 'W' * 77 + '...'),
    'lines': ('Uni\r\n\n of\tNordhaven', 'Uni of Nordhaven'),
    'right to left': ('\u202eUni\u2066 X', 'Uni X'),
}


@pytest.mark.parametrize('font', ['normal', 'large'])
@pytest.mark.parametrize(('name', 'shown'), HOSTILE.values(), ids=HOSTILE)
def test_foreign_names_are_plain_text_and_fit(request, qtbot, fake_moodle, name, shown, font):
    if font == 'large':
        request.getfixturevalue('large_font')
    page = request.getfixturevalue('login_page')
    fake_moodle.web_login.offer((name,), sitename=name)

    open_ways(page, qtbot, fake_moodle.base_url)
    let_qt_finish()

    step = page.ways_step
    provider_btn = step.button_of_provider(1)
    assert texts_of(step.card) == [shown, f'{fake_moodle.domain}, not encrypted']
    assert all(label.textFormat() is Qt.TextFormat.PlainText for label in step.card.findChildren(TextLabel))
    assert provider_btn.text() == shown.replace('&', '&&')
    assert provider_btn.shortcut().isEmpty()
    assert provider_btn.accessibleName() == f'Log in with {shown}'
    assert '<img' not in provider_btn.toolTip()
    assert cut_off_texts(page) + pages_that_scroll_sideways(page) == []
    shot(page, f'login-hostile-{shown[:3]}-{font}')


# --- The check of the address ---


@pytest.fixture
def late_answer(fake_moodle):
    "The Moodle has got the question for its settings, and waits with the answer."
    was_asked, may_answer = threading.Event(), threading.Event()
    answer = fake_moodle.web_login._tell_public_config

    def answer_late(request):
        was_asked.set()
        may_answer.wait(WAIT_MS / 1000)
        return answer(request)

    fake_moodle.web_login._tell_public_config = answer_late
    yield was_asked, may_answer
    may_answer.set()


@pytest.mark.parametrize('is_after_a_logout', [False, True])
def test_the_page_begins_in_the_address_field(window, is_after_a_logout):
    main_window = window()
    if is_after_a_logout:
        main_window.login_page.show_logged_out()

    assert focused(main_window) == 'moodle_address'


@pytest.mark.parametrize('way', ['button', 'escape'])
def test_an_answer_after_cancel_changes_nothing(login_page, qtbot, fake_moodle, late_answer, way):
    was_asked, may_answer = late_answer
    step = login_page.address_step
    step.url_input.setText(fake_moodle.base_url)
    step.continue_btn.click()
    qtbot.waitUntil(was_asked.is_set, timeout=WAIT_MS)
    while_checking = step.message.text(), focused(login_page), step.continue_btn.isEnabled()
    could_not_type = step.url_input.isReadOnly()

    if way == 'button':
        qtbot.keyClick(step.cancel_btn, Qt.Key.Key_Space)
    else:
        qtbot.keyClick(step.cancel_btn, Qt.Key.Key_Escape)
    may_answer.set()
    wait_for_the_login(login_page, qtbot)
    let_qt_finish()

    assert while_checking == ('Looking for your Moodle...', 'cancel_check', False)
    assert could_not_type
    assert login_page._views.currentWidget() is step
    assert login_page.ways_step is None
    assert focused(login_page) == 'moodle_address'
    assert step.message.isHidden()
    assert step.cancel_btn.isHidden()
    assert step.continue_btn.isEnabled()
    assert not step.url_input.isReadOnly()


# The kind, the technical text, the beginning of the message, its level and what has the focus
FAILED_CHECKS = [
    (SiteCheckKind.NOT_REACHABLE, 'refused', 'Nothing answers at this address.', 'error', 'moodle_address'),
    (SiteCheckKind.CERTIFICATE, '', 'The connection to this Moodle is not safe', 'error', 'moodle_address'),
    (SiteCheckKind.NO_MOODLE, '', 'A website answers at this address, but it is', 'error', 'moodle_address'),
    (SiteCheckKind.APPS_OFF, '', 'This Moodle does not let apps in', 'error', 'moodle_address'),
    (SiteCheckKind.MAINTENANCE, 'Back at 8', 'This Moodle is under maintenance.', 'warning', 'continue'),
    (SiteCheckKind.SERVER_PROBLEM, 'HTTP 503', 'Moodle has a problem at the moment.', 'warning', 'continue'),
    (SiteCheckKind.ONLY_HTTP, '', 'This Moodle does not encrypt the connection.', 'warning', 'moodle_address'),
]


def fail_check(monkeypatch, kind: SiteCheckKind, details: str = '') -> None:
    def fail(*_, **__):
        raise SiteCheckError(kind, details)

    monkeypatch.setattr(login_workers, 'find_moodle', fail)


@pytest.mark.parametrize(
    ('kind', 'details', 'beginning', 'level', 'focus'), FAILED_CHECKS, ids=[check[0].name for check in FAILED_CHECKS]
)
def test_a_failed_check_is_explained(login_page, qtbot, monkeypatch, kind, details, beginning, level, focus):
    fail_check(monkeypatch, kind, details)
    step = login_page.address_step
    step.url_input.setText('moodle.invalid')

    step.continue_btn.click()
    wait_for_the_login(login_page, qtbot)

    assert step.message.text().startswith(beginning)
    assert step.message.text().endswith(details)
    assert (step.message.level, focused(login_page)) == (level, focus)
    assert step.url_input.selectedText() == ('moodle.invalid' if focus == 'moodle_address' else '')
    assert step.accept_http_btn.isVisible() is (kind is SiteCheckKind.ONLY_HTTP)
    assert step.support_btn.isVisible() is (kind is SiteCheckKind.APPS_OFF)


@pytest.mark.parametrize(
    ('typed', 'message'),
    [
        ('  ', 'Enter the address of your Moodle.'),
        ('no address', 'This is not an address of a Moodle. Copy it from your browser.'),
    ],
)
def test_a_wrong_address_is_explained_without_a_check(login_page, typed, message):
    step = login_page.address_step
    step.url_input.setText(typed)

    step.continue_btn.click()

    assert not login_page._workers.is_running
    assert (step.message.text(), step.message.level) == (message, 'error')
    assert focused(login_page) == 'moodle_address'


def test_the_support_of_a_moodle_without_apps_gets_a_text(login_page, qtbot, monkeypatch):
    fail_check(monkeypatch, SiteCheckKind.APPS_OFF)
    step = login_page.address_step
    step.url_input.setText('https://student:secret-word@moodle.invalid/')
    step.continue_btn.click()
    wait_for_the_login(login_page, qtbot)

    step.support_btn.click()

    copied = QGuiApplication.clipboard().text()
    assert 'our Moodle (https://moodle.invalid/) does not allow it' in copied
    assert 'secret-word' not in copied
    assert 'Copied. Send it to the support of your university.' in texts_of(step)


def test_another_address_empties_all_fields(login_page, qtbot, fake_moodle):
    open_ways(login_page, qtbot, fake_moodle.base_url)
    login_page.ways_step.password_input.setText('secret')
    choose_way(login_page, LoginWay.TOKEN)
    login_page.token_login.token_input.setText(TOKEN)
    login_page.token_login.back_btn.click()

    login_page.ways_step.other_address_btn.click()
    let_qt_finish()
    selected = login_page.address_step.url_input.selectedText()
    typed = [line.text() for line in login_page.findChildren(QLineEdit)]
    open_ways(login_page, qtbot, fake_moodle.base_url)
    choose_way(login_page, LoginWay.TOKEN)

    assert selected == fake_moodle.base_url
    assert typed == [fake_moodle.base_url]
    assert login_page.ways_step.password_input.text() == ''
    assert login_page.token_login.token_input.text() == ''


# --- Logins that fail ---


def refuse(code: str):
    return lambda site, monkeypatch: monkeypatch.setattr(
        site, '_handle_login', lambda _request: site._json({'error': 'No', 'errorcode': code})
    )


def have_a_problem(site, monkeypatch) -> None:
    monkeypatch.setattr(site, '_handle_login', lambda _request: Response('Error', 500))


def lose_the_connection(_site, monkeypatch) -> None:
    def fail(*_):
        raise ConnectionError('refused')

    monkeypatch.setattr(login_page_module, 'check_password', fail)


def fill_the_disk(_site, monkeypatch) -> None:
    def fail(*_):
        raise PermissionError(13, 'Permission denied', 'config.json')

    monkeypatch.setattr('moodle_dl.config.ConfigHelper._write', fail)


FAILED_LOGINS = {
    'wrong password': (refuse('invalidlogin'), 'Moodle does not know this combination', 'password'),
    'not confirmed': (refuse('usernotconfirmed'), 'Your account is not confirmed yet.', 'log_in'),
    'password expired': (refuse('passwordisexpired'), 'Moodle wants you to change your password.', 'open_moodle'),
    'account refused': (refuse('cannotcreatetoken'), 'Your account may not log in with apps.', 'log_in'),
    'problem': (have_a_problem, 'Moodle has a problem at the moment.', 'log_in'),
    'not reachable': (lose_the_connection, 'Moodle can not be reached.', 'log_in'),
    'not saved': (fill_the_disk, 'This could not be saved.', 'log_in'),
}


@pytest.mark.parametrize(('fail', 'beginning', 'focus'), FAILED_LOGINS.values(), ids=FAILED_LOGINS)
def test_a_failed_login_is_explained(
    messages_are_followed_long, login_page, qtbot, fake_moodle, monkeypatch, fail, beginning, focus
):
    fail(fake_moodle, monkeypatch)
    open_ways(login_page, qtbot, fake_moodle.base_url)
    step = login_page.ways_step

    enter_password(login_page, fake_moodle.username, fake_moodle.password)
    wait_for_the_login(login_page, qtbot)

    assert step.password_message.text().startswith(beginning)
    assert step.password_message.level == 'error'
    assert focused(login_page) == focus
    assert step.open_moodle_btn.isVisible() is (focus == 'open_moodle')
    assert step.password_input.text() == fake_moodle.password
    qtbot.waitUntil(lambda: is_in_sight(step.password_message), timeout=WAIT_MS)


@pytest.mark.parametrize(
    ('providers', 'advice'), [((), 'open "Other ways to log in".'), (('Microsoft',), 'use the button above.')]
)
def test_a_wrong_password_leads_to_the_way_of_the_university(login_page, qtbot, fake_moodle, providers, advice):
    fake_moodle.web_login.offer(providers)
    open_ways(login_page, qtbot, fake_moodle.base_url)

    enter_password(login_page, 'student', 'wrong')
    wait_for_the_login(login_page, qtbot)

    assert login_page.ways_step.password_message.text().endswith(advice)


@pytest.mark.parametrize(('username', 'focus'), [('', 'username'), ('student', 'password')])
def test_an_empty_field_gets_the_focus(login_page, qtbot, fake_moodle, username, focus):
    open_ways(login_page, qtbot, fake_moodle.base_url)

    enter_password(login_page, username, '')

    assert not login_page._workers.is_running
    assert login_page.ways_step.password_message.text() == 'Enter your user name and your password.'
    assert focused(login_page) == focus


@pytest.mark.parametrize(
    ('token', 'beginning'),
    [
        ('', 'Enter a token.'),
        (TOKEN[:-1], 'This token is not complete.'),
        ('f' * 32, 'Moodle does not accept this token.'),
    ],
)
def test_a_wrong_token_is_explained(login_page, qtbot, fake_moodle, token, beginning):
    open_ways(login_page, qtbot, fake_moodle.base_url)
    choose_way(login_page, LoginWay.TOKEN)
    view = login_page.token_login

    view.token_input.setText(token)
    qtbot.keyClick(view.token_input, Qt.Key.Key_Return)
    wait_for_the_login(login_page, qtbot)

    assert view.status.text().startswith(beginning)
    assert focused(login_page) == 'token'
    assert view.token_input.text() == token
    assert view.back_btn.isEnabled()
    assert [call for call in fake_moodle.calls if call['wstoken'] == TOKEN[:-1]] == []


# --- Pages in the browser of the system ---


def test_forgotten_and_expired_passwords_lead_to_the_moodle(login_page, qtbot, fake_moodle, monkeypatch):
    opened = []
    monkeypatch.setattr(login_ways, 'open_link', lambda address: opened.append(address) or len(opened) < 3)
    refuse('passwordisexpired')(fake_moodle, monkeypatch)
    forgotten = f'{fake_moodle.base_url}login/forgot_password.php'
    fake_moodle.web_login.offer(forgottenpasswordurl=forgotten)
    open_ways(login_page, qtbot, fake_moodle.base_url)
    step = login_page.ways_step

    step.forgotten_btn.click()
    enter_password(login_page, 'student', 'old')
    wait_for_the_login(login_page, qtbot)
    step.open_moodle_btn.click()
    step.forgotten_btn.click()
    focus_after_forgotten = focused(login_page)
    step.open_moodle_btn.click()

    assert opened == [forgotten, fake_moodle.base_url, forgotten, fake_moodle.base_url]
    assert (
        step.password_message.text()
        == 'Your browser did not open. Open your Moodle there yourself to change your password.'
    )
    assert (focus_after_forgotten, focused(login_page)) == ('forgotten_password', 'open_moodle')
    assert step.open_moodle_btn.isVisible()


def test_the_other_ways_come_into_sight_also_if_a_click_gives_no_focus(
    messages_are_followed_long, login_page, qtbot, fake_moodle
):
    open_ways(login_page, qtbot, fake_moodle.base_url)
    login_page.resize(800, 420)
    let_qt_finish()
    step = login_page.ways_step
    last_way = step.button_of(LoginWay.TOKEN)
    step.username_input.setFocus()

    # Like on macOS, this moves no focus.
    step.others_btn.click()

    qtbot.waitUntil(lambda: is_in_sight(last_way), timeout=WAIT_MS)
    assert focused(login_page) == 'other_ways'


def test_google_opens_the_normal_browser_with_a_reason(login_page, qtbot, fake_moodle):
    fake_moodle.web_login.offer(('Google Workspace',), **NO_FORM)
    open_ways(login_page, qtbot, fake_moodle.base_url)

    login_page.ways_step.button_of_provider(1).click()

    steps = login_page.normal_browser
    assert steps.reason.text().startswith('Google often refuses the login in this window.')
    assert 'oauthsso=1' in steps.web_login.start_address


# --- Only with the keyboard ---


def press(qtbot, page, *keys: Qt.Key) -> None:
    for key in keys:
        qtbot.keyClick(page.window().focusWidget(), key)


def type_into(qtbot, page, text: str) -> None:
    qtbot.keyClicks(page.window().focusWidget(), text)


def go_to(qtbot, page, name: str) -> None:
    for _ in range(20):
        if focused(page) == name:
            return
        press(qtbot, page, Qt.Key.Key_Tab)
    raise AssertionError(f'Tab does not lead to {name}')


@pytest.fixture
def ways_by_keyboard(login_page, qtbot, fake_moodle):
    def go_there(**settings) -> None:
        fake_moodle.web_login.offer(**settings)
        login_page.address_step.url_input.setFocus()
        type_into(qtbot, login_page, fake_moodle.base_url)
        press(qtbot, login_page, Qt.Key.Key_Return)
        wait_for_the_login(login_page, qtbot)
        go_to(qtbot, login_page, 'continue_without_encryption')
        press(qtbot, login_page, Qt.Key.Key_Space)
        qtbot.waitUntil(lambda: login_page.ways_step is not None, timeout=WAIT_MS)
        wait_for_the_login(login_page, qtbot)

    return go_there


def test_password_login_with_the_keyboard(login_page, qtbot, fake_moodle, ways_by_keyboard):
    ways_by_keyboard()

    type_into(qtbot, login_page, fake_moodle.username)
    press(qtbot, login_page, Qt.Key.Key_Tab)
    type_into(qtbot, login_page, fake_moodle.password)
    with qtbot.waitSignal(login_page.login_successful, timeout=WAIT_MS):
        press(qtbot, login_page, Qt.Key.Key_Return)

    assert login_page.config.get_token() == TOKEN


def test_the_button_of_a_provider_opens_its_page_with_the_keyboard(login_page, qtbot, ways_by_keyboard):
    ways_by_keyboard(providers=('Microsoft', 'Nordhaven'), **NO_FORM)

    press(qtbot, login_page, Qt.Key.Key_Tab, Qt.Key.Key_Space)
    wait_for_the_login(login_page, qtbot)
    start_address = login_page.built_in_browser.web_view.web_login.start_address
    login_page.built_in_browser.back_btn.click()

    assert start_address.endswith('&oauthsso=2')
    assert focused(login_page) == 'provider_2'


def test_token_login_with_the_keyboard(login_page, qtbot, ways_by_keyboard):
    ways_by_keyboard()

    go_to(qtbot, login_page, 'other_ways')
    press(qtbot, login_page, Qt.Key.Key_Space)
    go_to(qtbot, login_page, 'other_way_token')
    press(qtbot, login_page, Qt.Key.Key_Space, Qt.Key.Key_Escape)
    after_escape = focused(login_page)
    press(qtbot, login_page, Qt.Key.Key_Space)
    type_into(qtbot, login_page, TOKEN)
    press(qtbot, login_page, Qt.Key.Key_Tab)
    type_into(qtbot, login_page, PRIVATE_TOKEN)
    with qtbot.waitSignal(login_page.login_successful, timeout=WAIT_MS):
        press(qtbot, login_page, Qt.Key.Key_Return)

    assert after_escape == 'other_way_token'
    assert (login_page.config.get_token(), login_page.config.get_privatetoken()) == (TOKEN, PRIVATE_TOKEN)


# --- Every state in a small window ---


LONG_NAME = 'Lernplattform der Technischen Hochschule Nordhaven'


def states_of_the_login(page, qtbot, site, monkeypatch):
    "Yields the name of each state."
    address = page.address_step
    yield 'address'
    page.show_logged_out()
    yield 'logged-out'
    address.url_input.setText(site.base_url)
    address.show_checking(True)
    yield 'checking'
    address.show_checking(False)
    for kind, details, *_ in FAILED_CHECKS:
        address.show_failure(SiteCheckError(kind, details))
        yield f'failed-{kind.name.lower()}'
    address.show_failure(SiteCheckError(SiteCheckKind.APPS_OFF))
    address.support_btn.click()
    yield 'text-for-support'
    for name, (settings, ways, _) in MOODLES.items():
        site.web_login.offer(**{'sitename': LONG_NAME, 'forgottenpasswordurl': f'{site.base_url}forgot'} | settings)
        open_ways(page, qtbot, site.base_url)
        yield f'ways-{name}'
        page.ways_step.others_btn.click()
        yield f'ways-{name}-others'
        if 'username' not in ways:
            page.ways_step.button_of(LoginWay.PASSWORD).click()
            yield f'ways-{name}-password'
    site.web_login.offer(('Microsoft',))
    open_ways(page, qtbot, site.base_url.replace('127.0.0.1', 'localhost'))
    yield 'ways-another-address'
    for name, (fail, *_) in FAILED_LOGINS.items():
        with monkeypatch.context() as patch:
            fail(site, patch)
            enter_password(page, site.username, site.password)
            wait_for_the_login(page, qtbot)
        yield f'login-failed-{name.replace(" ", "-")}'
    with monkeypatch.context() as patch:
        patch.setattr(login_ways, 'open_link', lambda _address: False)
        refuse('passwordisexpired')(site, patch)
        enter_password(page, site.username, site.password)
        wait_for_the_login(page, qtbot)
        page.ways_step.open_moodle_btn.click()
    yield 'browser-not-opened'
    choose_way(page, LoginWay.TOKEN)
    yield 'token'
    page.token_login.login_btn.click()
    yield 'token-missing'


@pytest.mark.parametrize('font', ['normal', 'large'])
@pytest.mark.parametrize('language', ['english', 'german'])
def test_every_state_fits_into_a_small_window(request, qtbot, fake_moodle, monkeypatch, language, font):
    if language == 'german':
        request.getfixturevalue('german')
    if font == 'large':
        request.getfixturevalue('large_font')
    page = request.getfixturevalue('login_page')
    problems = {}

    for state in states_of_the_login(page, qtbot, fake_moodle, monkeypatch):
        let_qt_finish()
        shot(page, f'login-{language}-{font}-{state}')
        found = cut_off_texts(page) + pages_that_scroll_sideways(page) + problems_of(page)
        if found:
            problems[state] = found

    assert problems == {}
