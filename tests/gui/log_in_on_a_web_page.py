"""
The login page of Moodle-DL with its real browser, in a process of its own: a browser that can not start ends its
whole process. The arguments are the folder, the address of the Moodle, name and password, and options of moodle-dl.
JavaScript plays the user, who first visits the addresses in VISITS (a JSON list), and then types.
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

    report = {}
    visits = json.loads(os.environ.get('VISITS', '[]'))

    def end(result: str, status: int) -> None:
        print(json.dumps(report | {'result': result}), flush=True)
        page.cleanup()
        # The browser is deleted by the event loop.
        QTimer.singleShot(0, lambda: app.exit(status))

    def play_the_user() -> None:
        if visits:
            page._web_view._page.runJavaScript(f'location.href = {json.dumps(visits.pop(0))}')
            return
        # Moodle still sends requests when the page is there, and a login beside them loses its session.
        pause = int(os.environ.get('PAUSE_BEFORE_TYPING_MS', '0'))
        script = LOG_IN % f'{json.dumps(user)}, {json.dumps(password)}'
        QTimer.singleShot(pause, lambda: page._web_view and page._web_view._page.runJavaScript(script))

    open_browser = page._open_browser

    def open_browser_and_listen(web_login) -> None:
        open_browser(web_login)
        browser_page = page._web_view._page
        report['saves_on_disk'] = not browser_page.profile().isOffTheRecord()
        report['unknown_schemes'] = browser_page.settings().unknownUrlSchemePolicy().name
        page._web_view.page_shown.connect(play_the_user)
        page._web_view.unencrypted_page_refused.connect(lambda: end('unencrypted', 6))
        page._web_view.login_not_offered.connect(lambda: end('not offered', 3))

    page._open_browser = open_browser_and_listen
    page.login_successful.connect(lambda: end('logged in', 0))
    page.login_failed.connect(lambda text: end(f'failed: {text}', 4))
    QTimer.singleShot(LIMIT_SECONDS * 1000, lambda: end('no end', 5))
    page.sso_open_btn.click()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
