"""
Finds out whether the built-in browser starts on this computer. Chromium ends its whole process if it can not, for
example without a sandbox, so a second process of Moodle-DL tries it.
"""

import asyncio
import logging
import os
import subprocess
import sys
import tempfile
import time
from enum import Enum, auto
from pathlib import Path
from typing import NoReturn

import moodle_dl
from moodle_dl.packaged_program import is_packaged

CHECK_OPTION = '--check-built-in-browser'
LIMIT_SECONDS = 10
_POLL_SECONDS = 0.05
_LONGEST_REASON = 2000
# The folder of Moodle-DL comes last, and with -P the current folder is left out: a file of a course could have the name
# of a module.
_START_MAIN = 'import sys; sys.path.append(sys.argv.pop(1)); from moodle_dl.main import main; main()'


class BrowserFault(Enum):
    NOT_INSTALLED = auto()
    DOES_NOT_START = auto()
    # It worked at first.
    STOPPED = auto()


# None until somebody wants to use the browser.
_does_start: bool | None = None


async def does_browser_start() -> bool:
    "The first answer counts until the program ends."
    global _does_start
    if _does_start is None:
        _does_start = await _try_browser(_check_command())
    return _does_start


def _check_command() -> list[str]:
    if is_packaged():
        return [sys.executable, CHECK_OPTION]
    folder = str(Path(moodle_dl.__file__).resolve().parent.parent)
    return [sys.executable, '-P', '-c', _START_MAIN, folder, CHECK_OPTION]


async def _try_browser(command: list[str]) -> bool:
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
            return False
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
            return True
        output.seek(0)
        reason = output.read().decode(errors='replace').strip()[-_LONGEST_REASON:]
    what_happened = f'did not answer within {LIMIT_SECONDS} s' if status is None else f'ended with status {status}'
    logging.warning('The built-in browser does not start, its check %s: %s', what_happened, reason)
    return False


def run_browser_check() -> NoReturn:
    "Runs in the second process, which ends with status 0 if the browser has shown a page."
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication

    app = QApplication(['moodle-dl'])
    profile = QWebEngineProfile()
    page = QWebEnginePage(profile)
    view = QWebEngineView()
    view.setPage(page)
    # What draws the pages has to start too, but nobody shall see a window.
    view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    page.loadFinished.connect(lambda is_loaded: app.exit(0 if is_loaded else 1))
    page.renderProcessTerminated.connect(lambda *_: app.exit(1))
    # Not forever if Moodle-DL itself is gone.
    QTimer.singleShot(LIMIT_SECONDS * 1000, lambda: app.exit(1))
    view.show()
    page.setHtml('<p>Moodle-DL</p>')
    # Without the end of Qt: a crash there would say nothing about the start.
    os._exit(app.exec())
