"""What the page Download says about a scan that did not work: the advice fits the reason."""

import errno
import sqlite3
import ssl

import pytest

pytest.importorskip('PySide6')

from PySide6.QtWidgets import QApplication  # noqa: E402

from moodle_dl.config import ConfigHelper  # noqa: E402
from moodle_dl.core.login import log_out  # noqa: E402
from moodle_dl.core.session import Session  # noqa: E402
from moodle_dl.gui.pages import download_page as download_page_module  # noqa: E402
from moodle_dl.moodle.request_helper import (  # noqa: E402
    BadStatusError,
    BusyMoodleError,
    NoWebServiceError,
    RequestRejectedError,
)
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN  # noqa: E402
from tests.gui.helpers import WAIT_MS, let_qt_finish, shot  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, pages_that_scroll_sideways  # noqa: E402

pytestmark = pytest.mark.gui

FAILED = 'The scan did not work'


def certificate_error() -> ConnectionError:
    error = ConnectionError('certificate verify failed')
    error.__context__ = ssl.SSLCertVerificationError()
    return error


@pytest.fixture
def page(window_with_courses, qtbot):
    with qtbot.waitActive(window_with_courses, timeout=WAIT_MS):
        window_with_courses.activateWindow()
    return window_with_courses.download_page


@pytest.fixture
def scan_that_fails(page, qtbot, monkeypatch):
    def scan(error: Exception) -> None:
        async def fail(*_args, **_options):
            raise error

        monkeypatch.setattr('moodle_dl.gui.workers.plan_sync', fail)
        page.scan_btn.setFocus()
        page.scan_btn.click()
        qtbot.waitUntil(lambda: page.panel.headline.text().endswith('did not work'), timeout=WAIT_MS)
        qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)

    return scan


@pytest.mark.parametrize(
    ('error', 'start', 'advice'),
    [
        (ConnectionError('x'), 'Moodle-DL could not reach your Moodle.', 'Check your internet connection'),
        (BusyMoodleError('x'), 'Your Moodle has a problem at the moment.', 'Scan again later.'),
        (BadStatusError(503, 'x'), 'Your Moodle is under maintenance.', 'Scan again later.'),
        (certificate_error(), 'The certificate of your Moodle is not valid.', 'Check the date and the time'),
        (NoWebServiceError(), 'Your Moodle does not let Moodle-DL in', 'ask the support of your university'),
        (OSError(errno.ENOSPC, 'x'), 'The disk with the folder {} is full.', 'Free up space'),
        (PermissionError(errno.EACCES, 'x'), 'Moodle-DL may not write to the folder {}.', 'Check the rights'),
        (sqlite3.DatabaseError('x'), 'Moodle-DL can not read its database', 'restart the computer'),
        (ConfigHelper.NoConfigError('x'), 'Moodle-DL can not read your settings.', 'log out and log in again'),
        (KeyError('x'), 'Something unexpected happened.', 'restart Moodle-DL'),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, Exception) else '',
)
def test_the_advice_fits_the_reason(page, scan_that_fails, workdir, error, start, advice):
    scan_that_fails(error)

    details = page.stats_label.text()
    assert details.startswith(start.format(workdir))
    assert advice in details
    assert ('log in again' in details) == isinstance(error, ConfigHelper.NoConfigError)
    assert ('internet' in details) == (type(error) is ConnectionError and error.__context__ is None)
    assert page.open_moodle_btn.isHidden()
    assert page.scan_btn.property('kind') == 'primary'
    assert QApplication.focusWidget() is page.scan_btn


def test_a_moodle_that_waits_for_the_user_can_be_opened(page, scan_that_fails, monkeypatch):
    opened = []
    monkeypatch.setattr(download_page_module, 'open_link', lambda address: opened.append(address) is None)
    scan_that_fails(RequestRejectedError('x', 'forcepasswordchangenotice'))
    shot(page.window(), 'download-scan-needs-the-browser')
    focus = QApplication.focusWidget()

    page.open_moodle_btn.click()
    is_message_shown_after_opening = page.browser_message.isVisible()
    monkeypatch.setattr(download_page_module, 'open_link', lambda _address: False)
    page.open_moodle_btn.click()

    [address] = opened
    assert page.stats_label.text().startswith('Moodle wants something from you first')
    assert focus is page.open_moodle_btn
    assert (page.open_moodle_btn.property('kind'), page.scan_btn.property('kind')) == ('primary', '')
    assert not is_message_shown_after_opening
    assert page.browser_message.text() == (f'Your browser did not open. Open this address yourself: {address}')
    assert address == page.config.get_moodle_URL().url_base


def test_after_a_full_scan_the_page_says_what_each_button_starts(page, scan_that_fails):
    page._is_full_scan = True
    page._show_scan_error(sqlite3.DatabaseError('x'), is_full=True)

    assert page.panel.headline.text() == 'The full scan did not work'
    assert page.stats_label.text().endswith(
        'restart the computer. "Scan again" starts a normal scan, "Full scan..." repeats the full one.'
    )


def test_a_damaged_database_says_nothing_about_the_internet_or_the_login(page, qtbot, workdir):
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    (workdir / 'moodle_state.db').write_bytes(b'no database ' * 1000)

    page.scan_btn.click()
    qtbot.waitUntil(lambda: page.panel.headline.text() == FAILED, timeout=WAIT_MS)

    shot(page.window(), 'download-scan-without-database')
    assert page.stats_label.text().startswith('Moodle-DL can not read its database')
    assert 'not a database' in page.empty_state._text.text()


def test_a_new_login_repairs_settings_that_were_damaged_while_the_window_is_open(page, qtbot, workdir):
    qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
    (workdir / 'config.json').write_text('{', encoding='utf-8')
    page.scan_btn.click()
    details = page.stats_label.text()

    log_out(Session(page.opts, page.config))
    page.config.set_tokens(TOKEN, PRIVATE_TOKEN)
    page.scan_btn.click()
    qtbot.waitUntil(lambda: page.panel.headline.text() == '2 files to download', timeout=WAIT_MS)

    assert details.startswith('Moodle-DL can not read your settings.')


@pytest.mark.parametrize('font', ['normal', 'large'])
def test_the_longest_advice_fits_into_a_small_window(german, request, font, monkeypatch):
    if font == 'large':
        request.getfixturevalue('large_font')
    window = request.getfixturevalue('window_with_courses')
    page = window.download_page
    monkeypatch.setattr(download_page_module, 'open_link', lambda _address: False)

    page._show_scan_error(RequestRejectedError('x', 'forcepasswordchangenotice'), is_full=True)
    page.open_moodle_btn.click()
    let_qt_finish()
    shot(window, f'download-scan-needs-the-browser-de-{font}')

    assert cut_off_texts(window) == []
    assert pages_that_scroll_sideways(window) == []
