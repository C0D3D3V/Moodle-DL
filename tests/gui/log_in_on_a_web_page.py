"""
The login page of Moodle-DL with its real browser, in a process of its own: a browser that can not start ends its
whole process. The arguments are the folder, the address of the Moodle, name and password, and options of moodle-dl.
JavaScript plays the user, who first visits the addresses in VISITS (a JSON list) or clicks on what has the #id there,
and then types. After a warning, the user clicks on AFTER_THE_WARNING, if it is given. With END_THE_BROWSER, the process
that shows the pages ends in place of a login.
With ACCEPT_HTTP, the user goes on without encryption when asked, and the program ends on the page that follows.
HOST_OF_GOOGLE takes the place of the real one, and the code in CHECK_OF_THE_BROWSER that of the check whether the
browser starts. If this check fails, the program ends with the page that the user sees then.
"""

import json
import os
import signal
import sys

from tests.gui.helpers import ENVIRONMENT_OF_THE_BROWSER, choose_way

os.environ.update(ENVIRONMENT_OF_THE_BROWSER)

import logging  # noqa: E402

from PySide6.QtCore import QStandardPaths, QTimer, QUrl  # noqa: E402

from moodle_dl.config import ConfigHelper  # noqa: E402
from moodle_dl.core.login_ways import LoginWay  # noqa: E402
from moodle_dl.gui import browser_check, web_login_view  # noqa: E402
from moodle_dl.gui.pages.login_page import LoginPage  # noqa: E402
from tests.conftest import make_opts  # noqa: E402

# A slow computer is no failure here.
browser_check.LIMIT_SECONDS = 60
# Longer, so that a check that hangs is reported with what it wrote
LIMIT_SECONDS = 2 * browser_check.LIMIT_SECONDS
if 'CHECK_OF_THE_BROWSER' in os.environ:
    browser_check._check_command = lambda: [sys.executable, '-c', os.environ['CHECK_OF_THE_BROWSER']]
web_login_view._LOGIN_OF_GOOGLE = os.environ.get('HOST_OF_GOOGLE', web_login_view._LOGIN_OF_GOOGLE)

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
    page.address_step.url_input.setText(address)
    page.address_step._address_with_accepted_http = address

    # What the browser said, in its order, and the last message that the user saw
    events = []
    clicks_after_the_warning = list(filter(None, [os.environ.get('AFTER_THE_WARNING')]))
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
        if events[-2:] == ['unencrypted', 'shown'] and 'ACCEPT_HTTP' in os.environ:
            end('opened without encryption', 0)
            return
        if last_page is not None:
            return
        if 'END_THE_BROWSER' in os.environ:
            os.kill(page.built_in_browser.web_view._page.renderProcessPid(), signal.SIGTERM)
            return
        if visits:
            target = json.dumps(visits.pop(0))
            click = f'document.querySelector({target}).click()'
            page.built_in_browser.web_view._page.runJavaScript(
                click if target.startswith('"#') else f'location.href = {target}'
            )
            return
        # Moodle still sends requests when the page is there, and a login beside them loses its session.
        pause = int(os.environ.get('PAUSE_BEFORE_TYPING_MS', '0'))
        script = LOG_IN % f'{json.dumps(user)}, {json.dumps(password)}'
        QTimer.singleShot(
            pause, lambda: page.built_in_browser.web_view and page.built_in_browser.web_view._page.runJavaScript(script)
        )

    def note_warning(event: str) -> None:
        events.append(event)
        report['message'] = page.built_in_browser.message.text()

    def leave() -> None:
        nonlocal last_page
        if last_page is not None:
            return
        login_page = QUrl(page.built_in_browser.web_view.web_login.login_address)
        if page.built_in_browser.web_view._page.requestedUrl().path() == login_page.path():
            last_page = login_page.path()
        else:
            go_to_the_home_page()

    def go_to_the_home_page() -> None:
        nonlocal last_page
        home_page = QUrl(page.built_in_browser.web_view.web_login.site.url_for_links)
        last_page = home_page.path()
        page.built_in_browser.web_view._page.setUrl(home_page)

    def on_load_finished() -> None:
        if page.built_in_browser.web_view is None:
            return
        # The browser answers in the order of the questions, so the view has already handled this page.
        page.built_in_browser.web_view._page.runJavaScript('location.pathname', 0, on_page_handled)

    def on_page_handled(path: str) -> None:
        nonlocal last_page
        if page.built_in_browser.web_view is None:
            return
        if path == last_page and clicks_after_the_warning:
            last_page = None
            click = f'document.querySelector({json.dumps(clicks_after_the_warning.pop())}).click()'
            page.built_in_browser.web_view._page.runJavaScript(click)
        elif path == last_page:
            report['message_at_the_end'] = page.built_in_browser.message.text()
            end(next(event for event in events if event != 'shown'), 3)
        elif last_page is None and events and events[-1] == 'unencrypted' and 'ACCEPT_HTTP' not in os.environ:
            go_to_the_home_page()

    def on_browser_stopped() -> None:
        report['message'] = page.normal_browser.reason.text()
        end('stopped', 6)

    on_browser_checked = page._on_built_in_browser_checked

    def end_without_the_browser(web_login, fault) -> None:
        on_browser_checked(web_login, fault)
        if fault is not None:
            report['message'] = page.normal_browser.reason.text()
            end(f'not opened: {fault.name}', 7)

    page._on_built_in_browser_checked = end_without_the_browser
    open_browser = page.built_in_browser.open

    def open_browser_and_listen(web_login, accept_any_certificate) -> None:
        open_browser(web_login, accept_any_certificate)
        view = page.built_in_browser.web_view
        report['saves_on_disk'] = not view._page.profile().isOffTheRecord()
        report['unknown_schemes'] = view._page.settings().unknownUrlSchemePolicy().name
        view.page_shown.connect(play_the_user)
        view.google_shown.connect(lambda: note_warning('google'))
        view.google_shown.connect(go_to_the_home_page)
        view.unencrypted_page_refused.connect(lambda: note_warning('unencrypted'))
        if 'ACCEPT_HTTP' in os.environ:
            # Not at once, because the browser still waits for the answer to its question.
            view.unencrypted_page_refused.connect(
                lambda: QTimer.singleShot(0, page.built_in_browser.accept_http_btn.click)
            )
        for warning, event in ((view.login_not_offered, 'not offered'), (view.only_password_can_help, 'only password')):
            warning.connect(lambda event=event: note_warning(event))
            # Not at once: the view can open the login page after the signal.
            warning.connect(lambda: QTimer.singleShot(0, leave))
        view._page.loadFinished.connect(on_load_finished)

    page.built_in_browser.open = open_browser_and_listen
    page.built_in_browser.browser_stopped.connect(on_browser_stopped)
    page.login_successful.connect(lambda: end('logged in', 0))
    page.login_failed.connect(lambda text: end(f'failed: {text}', 4))
    QTimer.singleShot(LIMIT_SECONDS * 1000, lambda: end('no end', 5))
    show_ways = page._show_ways

    def show_ways_and_open_the_login_page(*found) -> None:
        show_ways(*found)
        choose_way(page, LoginWay.LOGIN_PAGE)

    page._show_ways = show_ways_and_open_the_login_page
    page.address_step.continue_btn.click()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
