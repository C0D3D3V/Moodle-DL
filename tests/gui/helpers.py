import os
import re
import time
from pathlib import Path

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


def accept_http(login_page) -> None:
    "As if the user had already pressed the button for a login without encryption, for the address in the field."
    login_page._address_with_accepted_http = login_page.url_input.text()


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
    target = os.environ.get('MOODLE_DL_UI_SHOTS')
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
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
