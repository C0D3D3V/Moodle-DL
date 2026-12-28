"""The login page of the GUI."""

import base64
import logging
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6.QtWebEngineCore')

from PySide6.QtCore import QObject, QUrl  # noqa: E402

from moodle_dl.config import ConfigHelper  # noqa: E402
from moodle_dl.gui.pages import login_page  # noqa: E402
from moodle_dl.gui.pages.login_page import LoginPage  # noqa: E402
from moodle_dl.types import MoodleURL  # noqa: E402
from tests.conftest import make_opts  # noqa: E402
from tests.gui.helpers import WAIT_MS  # noqa: E402

pytestmark = pytest.mark.gui

SSO_TOKEN = '4b1f0c7de92a83655fd1b07ac3e84926'
SSO_PRIVATE_TOKEN = 'Zk3vQ9xWc7RtLm2YpA8sNd5HgJf6BeUo1iTqXyVzKrMwPnCbDhGjEaSl4F0u7OvI'
SSO_ANSWER = base64.b64encode(f'{"0a1b2c3d" * 4}:::{SSO_TOKEN}:::{SSO_PRIVATE_TOKEN}'.encode()).decode()
CALLBACK = f'moodledl://token={SSO_ANSWER}'
PASSWORD = 'correct-horse-battery'
LENGTH_OF_A_PIECE = 8


class UnparsedUrl:
    "Qt gives the answer only through some methods of QUrl, and which ones depends on its version."

    def __init__(self, **readable_parts):
        self._parts = readable_parts

    def scheme(self):
        return 'moodledl'

    def isValid(self):
        return False

    def __getattr__(self, name):
        return lambda: self._parts.get(name, b'' if name == 'toEncoded' else '')


class SchemeRequest(QObject):
    def __init__(self, url):
        super().__init__()
        self._url = url

    def requestUrl(self):
        return self._url

    def fail(self, _error):
        pass

    def reply(self, _content_type, _device):
        pass


def answer_through_navigation(page, url):
    intercepting_page = SimpleNamespace(token_received=SimpleNamespace(emit=page._on_sso_token_received))
    login_page._SSOInterceptPage.acceptNavigationRequest(intercepting_page, url, 'redirect', True)


def answer_through_scheme_handler(page, url):
    handler = login_page._SSOSchemeHandler()
    handler.token_received.connect(page._on_sso_token_received)
    handler.requestStarted(SchemeRequest(url))


READABLE_URLS = {
    'toString': UnparsedUrl(toString=CALLBACK),
    'toEncoded': UnparsedUrl(toEncoded=CALLBACK.encode()),
    'path': UnparsedUrl(path=f'//token={SSO_ANSWER}'),
    'authority': UnparsedUrl(authority=f'token={SSO_ANSWER}'),
}
WAYS_IN = {
    **{
        f'{way.__name__} {name}': lambda page, way=way, url=url: way(page, url)
        for way in (answer_through_navigation, answer_through_scheme_handler)
        for name, url in READABLE_URLS.items()
    },
    'title': lambda page: page._on_sso_title_changed(CALLBACK),
    'javascript': lambda page: page._on_js_location_result(CALLBACK),
}
UNREADABLE_CALLBACK = CALLBACK.replace('token=', 'token%3D')
DEFERRED = 'SSO navigation without a readable address'
WAYS_THAT_FAIL = {
    'navigation': (lambda page: answer_through_navigation(page, UnparsedUrl(toString=UNREADABLE_CALLBACK)), DEFERRED),
    'navigation of QUrl': (lambda page: answer_through_navigation(page, QUrl(UNREADABLE_CALLBACK)), DEFERRED),
    'scheme handler': (
        lambda page: answer_through_scheme_handler(page, UnparsedUrl(path=UNREADABLE_CALLBACK)),
        'SSO scheme handler without a readable address',
    ),
    'signal': (lambda page: page._on_sso_token_received(UNREADABLE_CALLBACK), 'but it contains no token'),
    'cut off answer': (
        lambda page: page._on_sso_title_changed(CALLBACK[:80]),
        'The login did not work: Incorrect padding',
    ),
}


def pieces_in(text: str, *secrets: str) -> set[str]:
    pieces = {
        secret[start : start + LENGTH_OF_A_PIECE]
        for secret in secrets
        for start in range(len(secret) - LENGTH_OF_A_PIECE + 1)
    }
    return {piece for piece in pieces if piece in text}


@pytest.fixture
def page(qtbot, workdir, caplog):
    # caplog shows the lines before the registered secrets are replaced.
    caplog.set_level(logging.DEBUG)
    opts = make_opts(workdir)
    new_page = LoginPage(ConfigHelper(opts), opts)
    qtbot.addWidget(new_page)
    new_page._sso_moodle_url = MoodleURL(use_http=False, domain='moodle.invalid', path='/')
    return new_page


@pytest.mark.parametrize('way_in', WAYS_IN.values(), ids=WAYS_IN)
def test_answer_of_the_sso_login_is_saved_but_not_logged(page, qtbot, caplog, way_in):
    with qtbot.waitSignal(page.login_successful, timeout=WAIT_MS):
        way_in(page)

    assert page.config.get_token() == SSO_TOKEN
    assert page.config.get_privatetoken() == SSO_PRIVATE_TOKEN
    assert 'SSO answer received through' in caplog.text
    assert pieces_in(caplog.text, SSO_TOKEN, SSO_PRIVATE_TOKEN, SSO_ANSWER) == set()


@pytest.mark.parametrize(('way_in', 'expected'), WAYS_THAT_FAIL.values(), ids=WAYS_THAT_FAIL)
def test_unusable_answer_of_the_sso_login_is_neither_logged_nor_shown(page, qtbot, caplog, way_in, expected):
    way_in(page)
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    assert expected in caplog.text + page.sso_status.text()
    assert pieces_in(caplog.text + page.sso_status.text(), SSO_TOKEN, SSO_PRIVATE_TOKEN, SSO_ANSWER) == set()


@pytest.mark.parametrize('user', ['', f'student:{PASSWORD}@'], ids=['plain address', 'address with a password'])
def test_opening_the_sso_login_logs_only_the_address_of_the_moodle(page, caplog, monkeypatch, user):
    passport = 'f00dfeedc0ffee11decafbad99887766'
    monkeypatch.setattr(login_page.secrets, 'token_hex', lambda _length: passport)
    # Without the web engine the page stops after it has built the address.
    monkeypatch.setattr(login_page, '_SSOInterceptPage', None)
    page.url_input.setText(f'https://{user}moodle.invalid')

    page._on_sso_open_clicked()

    assert 'Opening the SSO login of https://moodle.invalid/' in caplog.text
    assert pieces_in(caplog.text, passport, PASSWORD) == set()


@pytest.mark.parametrize('pasted', [CALLBACK, SSO_ANSWER, SSO_TOKEN, SSO_PRIVATE_TOKEN])
@pytest.mark.parametrize('method', ['sso', 'normal'])
def test_answer_in_the_address_field_is_neither_logged_nor_shown(page, qtbot, caplog, monkeypatch, pasted, method):
    monkeypatch.setattr(login_page, '_SSOInterceptPage', None)
    page.url_input.setText(pasted)
    page.username_input.setText('student')
    page.password_input.setText(PASSWORD)
    page.login_methods[method].radio.click()

    page._on_return_pressed()
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    assert page.address_status.text() == 'This is not an address of a Moodle. Copy it from your browser.'
    assert pieces_in(caplog.text, SSO_TOKEN, SSO_PRIVATE_TOKEN, SSO_ANSWER) == set()


def test_messages_of_web_pages_do_not_reach_the_console():
    "The method of Qt prints them."
    assert 'javaScriptConsoleMessage' in vars(login_page._SSOInterceptPage)


def test_address_without_a_scheme_can_have_another_address_in_its_query(page):
    page.url_input.setText('moodle.invalid/learn/?redirect=https://other.invalid')

    assert page._read_address().url_base == 'https://moodle.invalid/learn/'
