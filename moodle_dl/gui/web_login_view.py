"""The web pages of a login in a browser of their own. Needs QtWebEngine, so the import fails without it."""

import json
import logging
from typing import Any

from PySide6.QtCore import QUrl, Signal
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QVBoxLayout, QWidget

from moodle_dl.core.web_login import NextStep, WebLogin

# One call finds out where the browser is and reads the link, so no other page can come in between.
# %s is the address of the Moodle. Its path ends with a slash. JSON and not a list, because Qt 6.5 converts only texts.
_LOOK_AT_THE_PAGE = '''
(function (address) {
    const site = new URL(address);
    if (location.protocol === 'chrome-error:') return JSON.stringify({is_error_of_the_browser: true});
    if (location.origin !== site.origin || !location.pathname.startsWith(site.pathname)) return '{}';
    const link = document.getElementById('launchapp');
    return JSON.stringify({
        page: location.pathname.slice(site.pathname.length),
        link: link ? link.getAttribute('href') : null,
        is_logged_in: document.querySelector('a[href*="/login/logout.php"]') !== null,
    });
})(%s)
'''


class _Page(QWebEnginePage):
    unencrypted_page_refused = Signal()
    may_be_unencrypted = False

    def javaScriptConsoleMessage(self, _level, _message, _line_number, _source_id) -> None:
        "Qt would print what a page logs, and a page can log the answer of the login."

    def acceptNavigationRequest(self, url, navigation_type, is_main_frame: bool) -> bool:
        "Also asked before a redirect is followed and before a form is sent"
        if is_main_frame and url.scheme() == 'http' and not self.may_be_unencrypted:
            self.unencrypted_page_refused.emit()
            return False
        return super().acceptNavigationRequest(url, navigation_type, is_main_frame)


class WebLoginView(QWidget):
    """
    Shows the pages of one login. Cookies and pages are kept in memory only and are gone after close_pages().
    No address or title may be logged here, because they can hold secrets.
    """

    answer_received = Signal(str)
    # A page is there, and the user can go on.
    page_shown = Signal()
    # The page did not load, or this Moodle does not lead to an answer.
    login_not_offered = Signal()
    # The next page would be opened without encryption, and the user did not ask for that.
    unencrypted_page_refused = Signal()

    def __init__(self, web_login: WebLogin, accept_any_certificate: bool, parent: QWidget | None = None) -> None:
        "@param accept_any_certificate: Only of the Moodle itself"
        super().__init__(parent)
        self.web_login = web_login
        self._accept_any_certificate = accept_any_certificate
        self._site = QUrl(web_login.site.url_for_links)
        self._is_done = False
        # Then the warning stays, although the user can go on trying.
        self._has_warned = False
        self._was_page_refused = False

        # Without a name, a profile saves nothing on the disk.
        self._profile = QWebEngineProfile(self)
        self._page = _Page(self._profile, self)
        # Otherwise Qt can hand the answer over to the program that the system has registered for the Moodle app.
        self._page.settings().setUnknownUrlSchemePolicy(
            QWebEngineSettings.UnknownUrlSchemePolicy.DisallowUnknownUrlSchemes
        )
        self._page.may_be_unencrypted = web_login.may_be_unencrypted
        self._page.unencrypted_page_refused.connect(self._warn_of_unencrypted_page)
        self._page.certificateError.connect(self._on_certificate_error)
        self._page.loadStarted.connect(self._on_load_started)
        self._page.loadFinished.connect(self._on_load_finished)
        self._view = QWebEngineView()
        self._view.setPage(self._page)
        self.setFocusProxy(self._view)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._view)

    def set_accessible_name(self, name: str) -> None:
        self._view.setAccessibleName(name)

    def open(self) -> None:
        self._page.setUrl(QUrl(self.web_login.start_address))

    def close_pages(self) -> None:
        "The answer of this login is worth nothing afterwards."
        self._is_done = True
        self.web_login.end()
        self._page.loadFinished.disconnect(self._on_load_finished)
        # Qt demands this order: the profile goes last.
        self._view.setPage(None)
        self._page.deleteLater()
        self._profile.deleteLater()
        self.deleteLater()

    def _on_certificate_error(self, error) -> None:
        is_of_the_moodle = (error.url().host(), error.url().port(443)) == (self._site.host(), self._site.port(443))
        if self._accept_any_certificate and is_of_the_moodle:
            error.acceptCertificate()
        else:
            error.rejectCertificate()

    def _on_load_started(self) -> None:
        self._was_page_refused = False

    def _on_load_finished(self, is_loaded: bool) -> None:
        # False also for launch.php with an answer, because the page clicks on its link by itself.
        self._page.runJavaScript(
            _LOOK_AT_THE_PAGE % json.dumps(self.web_login.site.url_for_links),
            # Scripts of the page can not change what this world sees of itself.
            QWebEngineScript.ScriptWorldId.ApplicationWorld.value,
            lambda seen: self._look_at_page(json.loads(seen or '{}'), is_loaded),
        )

    def _warn_of_unencrypted_page(self) -> None:
        self._was_page_refused = True
        self.unencrypted_page_refused.emit()

    def _look_at_page(self, seen: dict[str, Any], is_loaded: bool) -> None:
        if self._is_done:
            return
        page, link = seen.get('page'), seen.get('link')
        if page == self.web_login.launch_page and link:
            logging.debug('The page of the Moodle has an answer')
            self._is_done = True
            self.answer_received.emit(link)
            return
        if self._was_page_refused:
            # The old page is still there. A step from there would only lead to the refused one again.
            return
        step = self.web_login.find_next_step(page, bool(seen.get('is_logged_in')))
        logging.debug('Page of the login: loaded=%s, next step: %s', is_loaded, step.name)
        # A click on a download or a mail address does not load a page either, and the old one stays.
        has_failed = bool(seen.get('is_error_of_the_browser'))
        if step in (NextStep.GIVE_UP, NextStep.GIVE_UP_AT_THE_LOGIN_PAGE):
            self._has_warned = has_failed = True
        if has_failed:
            self.login_not_offered.emit()
        if step in (NextStep.OPEN_THE_LOGIN_PAGE, NextStep.GIVE_UP_AT_THE_LOGIN_PAGE):
            self._page.setUrl(QUrl(self.web_login.login_address))
        elif step is NextStep.OPEN_THE_START_AGAIN:
            self.open()
        elif not has_failed and not self._has_warned:
            self.page_shown.emit()
