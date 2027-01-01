import os
import re
import subprocess
import time
from pathlib import Path

import pytest

from moodle_dl.core.login_ways import LoginWay
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN, resource_module, section
from tests.fake_web_login import make_answer

PDF = b'%PDF-1.4 gui test\n'
WAIT_MS = 30_000
# The offscreen platform has no graphics card, and the computers of the CI may not allow the sandbox.
ENVIRONMENT_OF_THE_BROWSER = {
    'QT_QPA_PLATFORM': 'offscreen',
    'QT_QUICK_BACKEND': 'software',
    'QTWEBENGINE_CHROMIUM_FLAGS': '--disable-gpu',
    'QTWEBENGINE_DISABLE_SANDBOX': '1',
}
LENGTH_OF_A_PIECE = 8


def run_program_with_browser(
    command: list[str], output: Path, limit_seconds: float, **environment: str
) -> tuple[int, str]:
    """
    @param output: A new file for everything that the program writes
    @return: The status of its end, and what it has written
    """
    # Not a pipe: a process of the browser that still runs would keep it open.
    with output.open('wb') as file:
        try:
            status = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=file,
                stderr=subprocess.STDOUT,
                env=os.environ | environment,
                timeout=limit_seconds,
                check=False,
            ).returncode
        except subprocess.TimeoutExpired:
            status = None
    written = output.read_text(encoding='utf-8', errors='replace')
    if status is None:
        pytest.fail(f'The program did not end in {limit_seconds} seconds and was stopped. It wrote:\n{written}')
    return status, written


def open_ways(login_page, qtbot, address: str, accepts_http: bool = True) -> None:
    "Goes through the first step of the login. The fake Moodle without a certificate needs the consent."
    step = login_page.address_step
    step.show_address(address)
    if accepts_http:
        step._address_with_accepted_http = address
    before = login_page.ways_step
    step.continue_btn.click()
    qtbot.waitUntil(
        lambda: login_page.ways_step not in (None, before) and not login_page._workers.is_running, timeout=WAIT_MS
    )


def enter_password(login_page, username: str, password: str) -> None:
    step = login_page.ways_step
    step.username_input.setText(username)
    step.password_input.setText(password)
    step.login_btn.click()


def choose_way(login_page, way: LoginWay) -> None:
    "Also one of the other ways, which are closed at first."
    step = login_page.ways_step
    if not step.button_of(way).isVisible():
        step.others_btn.click()
    assert step.button_of(way).isVisible()
    step.button_of(way).click()


def open_built_in_browser(login_page, qtbot):
    "@return: Its web view, for example the one of tests/gui/fake_browser.py"
    choose_way(login_page, LoginWay.LOGIN_PAGE)
    qtbot.waitUntil(
        lambda: login_page.built_in_browser.web_view is not None and not login_page._workers.is_running,
        timeout=WAIT_MS,
    )
    return login_page.built_in_browser.web_view


def wait_for_the_login(login_page, qtbot) -> None:
    "Until its worker has ended and the page shows the result."
    qtbot.waitUntil(lambda: not login_page._workers.is_running, timeout=WAIT_MS)


def answer_for(web_login) -> str:
    passport = re.search('passport=([0-9a-f]+)', web_login.start_address)[1]
    return make_answer(web_login.site.url_base.rstrip('/'), passport, TOKEN, PRIVATE_TOKEN)


def pieces_in(text: str, *secrets: str) -> set[str]:
    pieces = {
        secret[start : start + LENGTH_OF_A_PIECE]
        for secret in secrets
        for start in range(len(secret) - LENGTH_OF_A_PIECE + 1)
    }
    return {piece for piece in pieces if piece in text}


def let_qt_finish() -> None:
    "Qt handles all events that wait, for example those that lay out a page, and the events that follow from them."
    from PySide6.QtCore import QAbstractEventDispatcher, QCoreApplication, QEvent, QEventLoop

    dispatcher = QAbstractEventDispatcher.instance()
    deadline = time.monotonic() + WAIT_MS / 1000
    while dispatcher.processEvents(QEventLoop.ProcessEventsFlag.AllEvents):
        assert time.monotonic() < deadline, 'The events never end'
    # processEvents() leaves out what waits for its deletion.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def shot(widget, name: str) -> None:
    "As <name>.png, or <name>-<case>.png in a test with several cases, so that each picture has one test that takes it."
    target = os.environ.get('MOODLE_DL_UI_SHOTS')
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        case = re.search(r'\[(.*)\]', os.environ['PYTEST_CURRENT_TEST'])
        if case:
            name += '-' + re.sub(r'\W+', '-', case[1]).strip('-')
        let_qt_finish()
        widget.grab().save(str(Path(target) / f'{name}.png'))


def wait_for_the_end_of_the_download(qtbot, page) -> None:
    "The file on disk is no sign of the end: it exists, still empty, from the start of its download."
    qtbot.waitUntil(lambda: not page.scan_btn.isHidden(), timeout=WAIT_MS)


def add_course(site):
    url = site.add_file('9/mod_resource/content/1/intro.pdf', PDF)
    site.add_course(
        303, 'Databases', [section(31, 'Intro', [resource_module(701, 'Intro', url, 'intro.pdf', len(PDF), 1)])]
    )


def open_every_page(main_window, qtbot):
    "Yields the name of each page, and of each part of a page that hides the other parts."
    yield 'download'
    page = main_window.config_page
    main_window.act_config.trigger()
    qtbot.waitUntil(lambda: bool(page._course_checkboxes), timeout=WAIT_MS)
    yield 'courses'
    page.tabs.setCurrentWidget(page.options_tab)
    yield 'courses-options'
    main_window.act_settings.trigger()
    yield 'settings'
    main_window.act_notifications.trigger()
    for number in range(main_window.notifications_page.tabs.count()):
        main_window.notifications_page.tabs.setCurrentIndex(number)
        yield f'notifications-{number}'
