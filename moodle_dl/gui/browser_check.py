"""
Finds out whether the built-in browser can be used on this computer. Chromium ends its whole process if it can not
start, for example without a sandbox, so a second process of Moodle-DL tries it.
"""

import asyncio
import faulthandler
import logging
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from enum import Enum, auto
from pathlib import Path
from typing import NoReturn

import moodle_dl
from moodle_dl.error_text import describe_error
from moodle_dl.packaged_program import CHECK_BROWSER_OPTION, is_packaged

_import_error: ImportError | None = None
try:
    from moodle_dl.gui.web_login_view import WebLoginView
except ImportError as error:
    WebLoginView = None
    _import_error = error

LIMIT_SECONDS = 10
# For a second process that hangs while Moodle-DL is gone and can not stop it.
SECONDS_UNTIL_THE_CHECK_ENDS_ITSELF = 120
_POLL_SECONDS = 0.05
_LONGEST_REASON = 2000
# The folder of Moodle-DL comes last, and with -P the current folder is left out: a file of a course could have the name
# of a module.
_START_MAIN = 'import sys; sys.path.append(sys.argv.pop(1)); from moodle_dl.main import main; main()'


class BrowserFault(Enum):
    NOT_INSTALLED = auto()
    DOES_NOT_START = auto()
    # Now. It can work the next time.
    TOO_SLOW = auto()
    # It worked at first.
    STOPPED = auto()


# The answer of a check counts until the program ends, except TOO_SLOW, which proves nothing.
_is_checked = False
_fault_of_the_check: BrowserFault | None = None


async def find_browser_fault() -> BrowserFault | None:
    "@return: None if the built-in browser works. The log says more about a fault."
    global _is_checked, _fault_of_the_check
    if _import_error is not None:
        logging.warning('The built-in browser can not be loaded: %s', describe_error(_import_error))
        # Otherwise PySide6-WebEngine is there, but lacks a library of the system.
        is_missing = isinstance(_import_error, ModuleNotFoundError)
        return BrowserFault.NOT_INSTALLED if is_missing else BrowserFault.DOES_NOT_START
    if not _is_checked:
        fault = await _try_browser(_check_command())
        if fault is BrowserFault.TOO_SLOW:
            return fault
        _is_checked, _fault_of_the_check = True, fault
    return _fault_of_the_check


def _check_command() -> list[str]:
    if is_packaged():
        return [sys.executable, CHECK_BROWSER_OPTION]
    folder = str(Path(moodle_dl.__file__).resolve().parent.parent)
    return [sys.executable, '-P', '-c', _START_MAIN, folder, CHECK_BROWSER_OPTION]


async def _try_browser(command: list[str]) -> BrowserFault | None:
    # Not a pipe: a process of the browser that still runs would keep it open.
    with tempfile.TemporaryFile() as output:
        try:
            # With the environment of this program, because the browser needs the libraries of the package.
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except OSError as error:
            logging.warning('The check of the built-in browser could not start: %s', error)
            return BrowserFault.DOES_NOT_START
        try:
            # Not with asyncio.subprocess, which the event loop of Moodle-DL does not have on Windows.
            deadline = time.monotonic() + LIMIT_SECONDS
            while process.poll() is None and time.monotonic() < deadline:
                await asyncio.sleep(_POLL_SECONDS)
            status = process.poll()
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
        if status == 0:
            logging.debug('The built-in browser starts')
            return None
        output.seek(0)
        reason = output.read().decode(errors='replace').strip()[-_LONGEST_REASON:]
    if status is None:
        logging.warning('The built-in browser did not start within %s s: %s', LIMIT_SECONDS, reason)
        return BrowserFault.TOO_SLOW
    logging.warning('The built-in browser does not start, its check ended with status %s: %s', status, reason)
    return BrowserFault.DOES_NOT_START


def run_browser_check(address: str | None = None) -> NoReturn:
    """
    Runs in the second process, which ends with status 0 if the browser has shown a page.
    @param address: Of a Moodle whose login page is shown, with any certificate. Otherwise the page needs no network.
    """
    # Not a timer of Qt, which would hang too.
    faulthandler.dump_traceback_later(SECONDS_UNTIL_THE_CHECK_ENDS_ITSELF, exit=True, file=open(os.devnull, 'w'))

    from PySide6.QtCore import Qt
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication

    app = QApplication(['moodle-dl'])
    if address is not None:
        login = _open_login_page(address, app.exit)
        login.show()
        os._exit(app.exec())
    profile = QWebEngineProfile()
    page = QWebEnginePage(profile)
    view = QWebEngineView()
    view.setPage(page)
    # What draws the pages has to start too, but nobody shall see a window.
    view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    page.loadFinished.connect(lambda is_loaded: app.exit(0 if is_loaded else 1))
    page.renderProcessTerminated.connect(lambda *_: app.exit(1))
    view.show()
    page.setHtml('<p>Moodle-DL</p>')
    # Without the end of Qt: a crash there would say nothing about the start.
    os._exit(app.exec())


def _open_login_page(address: str, end: Callable[[int], None]) -> 'WebLoginView':
    from PySide6.QtCore import Qt

    from moodle_dl.core.public_settings import TypeOfLogin
    from moodle_dl.core.site_check import SiteCheck, parse_address
    from moodle_dl.core.web_login import start_web_login

    # Not with check_site(), which would refuse the certificate.
    site = parse_address(address)
    site_check = SiteCheck(site, wwwroot=address, name='', type_of_login=TypeOfLogin.EMBEDDED_BROWSER)
    view = WebLoginView(start_web_login(site_check), accept_any_certificate=True)
    view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    view.page_shown.connect(lambda: end(0))
    for failure in (view.login_not_offered, view.unencrypted_page_refused, view.browser_stopped):
        failure.connect(lambda: end(1))
    view.open()
    return view
