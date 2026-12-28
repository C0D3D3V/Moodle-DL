"""
The login page of Moodle-DL with its real browser, in a process of its own: a browser that can not start ends its
whole process. The arguments are the folder, the address of the Moodle, and options of moodle-dl. A user who types
into the pages is played by JavaScript.
"""

import json
import os
import sys

# The offscreen platform has no graphics card, and the computers of the CI may not allow the sandbox.
os.environ.update(
    QT_QPA_PLATFORM='offscreen',
    QT_QUICK_BACKEND='software',
    QTWEBENGINE_CHROMIUM_FLAGS='--disable-gpu',
    QTWEBENGINE_DISABLE_SANDBOX='1',
)

import logging  # noqa: E402

from PySide6.QtCore import QStandardPaths, QTimer  # noqa: E402

from moodle_dl.config import ConfigHelper  # noqa: E402
from moodle_dl.gui.pages.login_page import LoginPage  # noqa: E402
from tests.conftest import make_opts  # noqa: E402

LIMIT_SECONDS = 60
LOG_IN = '''
(function (user, password) {
    const name = document.getElementById('username');
    if (!name) return false;
    name.value = user;
    document.getElementById('password').value = password;
    document.getElementById('loginbtn').click();
    return true;
})(%s)
'''


def main(folder: str, address: str, user: str, password: str, *options: str) -> int:
    from PySide6.QtWidgets import QApplication

    logging.basicConfig(level=logging.DEBUG, stream=sys.stderr)
    QStandardPaths.setTestModeEnabled(True)
    app = QApplication(['log_in_on_a_web_page'])
    opts = make_opts(folder, *options)
    page = LoginPage(ConfigHelper(opts), opts)
    page.resize(800, 600)
    page.show()
    page.url_input.setText(address)
    page.login_methods['sso'].radio.click()

    saves_on_disk = []

    def end(result: str, status: int) -> None:
        print(json.dumps({'result': result, 'saves_on_disk': saves_on_disk}), flush=True)
        page.cleanup()
        # The browser is deleted by the event loop.
        QTimer.singleShot(0, lambda: app.exit(status))

    def type_name_and_password() -> None:
        # Moodle still sends requests when the page is there, and a login beside them loses its session.
        pause = int(os.environ.get('PAUSE_BEFORE_TYPING_MS', '0'))
        script = LOG_IN % f'{json.dumps(user)}, {json.dumps(password)}'
        QTimer.singleShot(pause, lambda: page._web_view and page._web_view._page.runJavaScript(script))

    open_browser = page._open_browser

    def open_browser_and_listen(web_login) -> None:
        open_browser(web_login)
        saves_on_disk.append(not page._web_view._profile.isOffTheRecord())
        page._web_view.page_shown.connect(type_name_and_password)
        page._web_view.login_not_offered.connect(lambda: end('not offered', 3))

    page._open_browser = open_browser_and_listen
    page.login_successful.connect(lambda: end('logged in', 0))
    page.login_failed.connect(lambda text: end(f'failed: {text}', 4))
    QTimer.singleShot(LIMIT_SECONDS * 1000, lambda: end('no end', 5))
    page.sso_open_btn.click()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
