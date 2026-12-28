"""
The login page of Moodle-DL with its real browser, in a process of its own: a browser that can not start ends its
whole process. The arguments are the folder, the address of the Moodle, name and password, and options of moodle-dl.
JavaScript plays the user, who first visits the addresses in VISITS (a JSON list) or clicks on what has the #id there,
and then types.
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

from PySide6.QtCore import QStandardPaths, QTimer, QUrl  # noqa: E402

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

    # What the browser said, in its order, and the last message that the user saw
    events = []
    report = {'events': events}
    visits = json.loads(os.environ.get('VISITS', '[]'))
    # After a warning, the program ends on the next page: the login page if the view opens it, else the home page, to
    # which the user goes. When it is there, everything that followed the warning is over.
    last_page = None

    def end(result: str, status: int) -> None:
        print(json.dumps(report | {'result': result}), flush=True)
        page.cleanup()
        # The browser is deleted by the event loop.
        QTimer.singleShot(0, lambda: app.exit(status))

    def play_the_user() -> None:
        events.append('shown')
        if last_page is not None:
            return
        if visits:
            target = json.dumps(visits.pop(0))
            click = f'document.querySelector({target}).click()'
            page._web_view._page.runJavaScript(click if target.startswith('"#') else f'location.href = {target}')
            return
        # Moodle still sends requests when the page is there, and a login beside them loses its session.
        pause = int(os.environ.get('PAUSE_BEFORE_TYPING_MS', '0'))
        script = LOG_IN % f'{json.dumps(user)}, {json.dumps(password)}'
        QTimer.singleShot(pause, lambda: page._web_view and page._web_view._page.runJavaScript(script))

    def note_warning(event: str) -> None:
        events.append(event)
        report['message'] = page.browser_message.text()

    def leave() -> None:
        nonlocal last_page
        if last_page is not None:
            return
        login_page = QUrl(page._web_view.web_login.login_address)
        if page._web_view._page.requestedUrl().path() == login_page.path():
            last_page = login_page.path()
        else:
            go_to_the_home_page()

    def go_to_the_home_page() -> None:
        nonlocal last_page
        home_page = QUrl(page._web_view.web_login.site.url_for_links)
        last_page = home_page.path()
        page._web_view._page.setUrl(home_page)

    def on_load_finished() -> None:
        if page._web_view is None:
            return
        # The browser answers in the order of the questions, so the view has already handled this page.
        page._web_view._page.runJavaScript('location.pathname', 0, on_page_handled)

    def on_page_handled(path: str) -> None:
        if page._web_view is None:
            return
        if path == last_page:
            report['message_at_the_end'] = page.browser_message.text()
            end(next(event for event in events if event != 'shown'), 3)
        elif last_page is None and events and events[-1] == 'unencrypted':
            go_to_the_home_page()

    open_browser = page._open_browser

    def open_browser_and_listen(web_login) -> None:
        open_browser(web_login)
        view = page._web_view
        report['saves_on_disk'] = not view._page.profile().isOffTheRecord()
        report['unknown_schemes'] = view._page.settings().unknownUrlSchemePolicy().name
        view.page_shown.connect(play_the_user)
        view.unencrypted_page_refused.connect(lambda: note_warning('unencrypted'))
        view.login_not_offered.connect(lambda: note_warning('not offered'))
        # Not at once: the view can open the login page after the signal.
        view.login_not_offered.connect(lambda: QTimer.singleShot(0, leave))
        view._page.loadFinished.connect(on_load_finished)

    page._open_browser = open_browser_and_listen
    page.login_successful.connect(lambda: end('logged in', 0))
    page.login_failed.connect(lambda text: end(f'failed: {text}', 4))
    QTimer.singleShot(LIMIT_SECONDS * 1000, lambda: end('no end', 5))
    page.sso_open_btn.click()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
