from __future__ import annotations

import logging
import re
import secrets

from PySide6.QtCore import QBuffer, Qt, QUrl, Signal
from PySide6.QtGui import QCursor, QKeySequence
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.config import ConfigHelper
from moodle_dl.core.login import save_login
from moodle_dl.core.session import Session
from moodle_dl.error_text import describe_address, describe_error
from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.theme import (
    ICON_IN_A_CARD,
    SPACE,
    SPACE_BESIDE_A_PAGE,
    SPACE_BESIDE_THE_LOGIN,
    SPACE_LARGE,
    icon_size,
)
from moodle_dl.gui.widgets.forms import ChoiceCard, ChoiceGroup, button, field, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import PageScroll
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import LoginWorker, SSOTokenWorker
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.types import MoodleURL

# Custom QWebEnginePage that intercepts moodledl:// navigations.
# This replaces the broken QWebEngineUrlSchemeHandler approach. Qt's URL
# parser strips token data from custom-scheme URLs, but
# acceptNavigationRequest() receives the QUrl before scheme-specific parsing.
# No address, title or part of one may be logged here: the answer of the login holds the tokens in base64.
try:
    from PySide6.QtWebEngineCore import QWebEnginePage as _QWebEnginePage
    from PySide6.QtWebEngineCore import (
        QWebEngineUrlRequestJob,
        QWebEngineUrlSchemeHandler,
    )

    def _extract_sso_url(url) -> str | None:
        """Try multiple QUrl methods to extract a string containing 'token='."""
        # Method 1: toString()
        s = url.toString()
        if s and 'token=' in s:
            return s

        # Method 2: toEncoded(): raw bytes may survive when QUrl is "invalid"
        try:
            raw = url.toEncoded()
            if raw:
                s = bytes(raw).decode('utf-8', errors='replace')
                if 'token=' in s:
                    return s
        except Exception:
            pass

        # Method 3: path(): with Syntax.Path, data may land here as //token=...
        path = url.path()
        if path and 'token=' in path:
            return path

        # Method 4: authority()/host(): Qt may misparse token=... as authority
        for accessor in (url.authority, url.host, url.userInfo, url.fragment, url.query):
            try:
                val = accessor()
                if val and 'token=' in val:
                    return val
            except Exception:
                pass

        return None

    class _SSOInterceptPage(_QWebEnginePage):
        """QWebEnginePage that intercepts moodledl:// navigations."""

        token_received = Signal(str)

        def javaScriptConsoleMessage(self, _level, _message, _line_number, _source_id) -> None:
            "Qt would print what a page logs, and a page can log the answer of the login."

        def acceptNavigationRequest(self, url, nav_type, is_main_frame):
            logging.debug('Navigation request: type=%s scheme=%s', nav_type, url.scheme())
            if url.scheme() == 'moodledl':
                extracted = _extract_sso_url(url)
                if extracted:
                    logging.info('SSO answer received through the navigation')
                    self.token_received.emit(extracted)
                    return False  # Block navigation, token captured
                # Extraction failed, let navigation proceed to scheme handler
                logging.info('SSO navigation without a readable address, deferring to scheme handler')
                return True
            return super().acceptNavigationRequest(url, nav_type, is_main_frame)

    class _SSOSchemeHandler(QWebEngineUrlSchemeHandler):
        """Fallback handler for moodledl:// scheme."""

        token_received = Signal(str)

        def requestStarted(self, request) -> None:
            url = request.requestUrl()
            extracted = _extract_sso_url(url)
            if extracted:
                logging.info('SSO answer received through the scheme handler')
                self.token_received.emit(extracted)
                request.fail(QWebEngineUrlRequestJob.Error.RequestDenied)
                return
            # QUrl extraction failed, serve HTML that reports URL via JavaScript
            logging.info('SSO scheme handler without a readable address, serving JS title probe')
            html = (
                b'<html><head><script>'
                b'document.title = window.location.href;'
                b'</script></head>'
                b'<body>Completing SSO login...</body></html>'
            )
            buf = QBuffer(request)
            buf.setData(html)
            buf.open(QBuffer.OpenModeFlag.ReadOnly)
            request.reply(b'text/html', buf)

except ImportError:
    _SSOInterceptPage = None
    _SSOSchemeHandler = None


_LETTERS_WITH_WELCOME = 90
_LETTERS_WITH_MUCH_ROOM = 125


class LoginPage(QWidget):
    login_successful = Signal()
    login_failed = Signal(str)

    def __init__(self, config: ConfigHelper, opts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self._workers = WorkerSlot(self)
        self._sso_profile = None
        self._sso_page = None
        self._sso_scheme_handler = None
        self._sso_token_received = False

        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._views = QStackedWidget()
        self._views.addWidget(self._build_form_view())
        self._views.addWidget(self._build_browser_view())
        layout.addWidget(self._views)
        self._choose_method('normal')
        self._prefill_url()

    def _build_form_view(self) -> QWidget:
        view = QWidget()
        columns = QHBoxLayout(view)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(0)
        self._welcome = self._build_welcome()
        columns.addWidget(self._welcome, 1)

        self._form = PageScroll()
        form = self._form.content
        form.addStretch()
        form.addWidget(text_label(self.tr('Log in to Moodle'), 'headline'))
        self.logged_out_message = Message()
        form.addWidget(self.logged_out_message)

        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText('https://moodle.example.com')
        self.url_input.returnPressed.connect(self._on_return_pressed)
        form.addLayout(
            field(
                'moodle_address',
                self.tr('Address of your Moodle'),
                self.url_input,
                self.tr('Copy it from your browser.'),
            )
        )
        self.address_status = Message()
        form.addWidget(self.address_status)

        question = self.tr('How do you log in to Moodle?')
        form.addWidget(text_label(question, 'label'))
        self._method_buttons = ChoiceGroup(self)
        self.login_methods: dict[str, ChoiceCard] = {}
        for method, icon, name, explanation in (
            (
                'normal',
                'user',
                self.tr('User name and password'),
                self.tr('If you type them directly into Moodle.'),
            ),
            (
                'sso',
                'landmark',
                self.tr('Login page of my university'),
                self.tr('If your browser leads you to a page of your university when you log in (SSO).'),
            ),
            ('token', 'key-round', self.tr('Token'), self.tr('For experts who already have a Moodle token.')),
        ):
            card = ChoiceCard(icon, name, explanation, question)
            card.radio.setObjectName(f'login_method_{method}')
            card.radio.toggled.connect(lambda checked, method=method: checked and self._show_fields_of(method))
            self._method_buttons.addButton(card.radio)
            self.login_methods[method] = card
            form.addWidget(card)

        self._fields = {
            'sso': self._build_sso_fields(),
            'normal': self._build_password_fields(),
            'token': self._build_token_fields(),
        }
        for fields in self._fields.values():
            form.addWidget(fields)
        form.addStretch()
        columns.addWidget(self._form, 2)
        return view

    def _build_welcome(self) -> QFrame:
        welcome = QFrame()
        welcome.setObjectName('welcome')
        layout = QVBoxLayout(welcome)
        layout.setContentsMargins(SPACE_BESIDE_A_PAGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE_LARGE)
        layout.addStretch()
        layout.addWidget(text_label(self.tr('Your course files,\non your computer'), 'welcome title'))
        layout.addSpacing(SPACE)
        for icon, step, explanation in (
            ('log-in', self.tr('Log in once'), self.tr('Your password is not saved.')),
            ('list-checks', self.tr('Choose your courses'), self.tr('And what to download from them.')),
            ('download', self.tr('Download'), self.tr('Later only what is new or changed.')),
        ):
            row = QHBoxLayout()
            row.setSpacing(SPACE)
            icon_label = QLabel()
            set_label_icon(icon_label, icon, 'on_welcome', icon_size(ICON_IN_A_CARD))
            row.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignTop)
            texts = QVBoxLayout()
            texts.setSpacing(0)
            texts.addWidget(text_label(step, 'heading'))
            texts.addWidget(text_label(explanation))
            row.addLayout(texts, 1)
            layout.addLayout(row)
        layout.addStretch()
        return welcome

    def _build_password_fields(self) -> QWidget:
        fields, layout = self._new_fields()
        self.username_input = QLineEdit()
        self.username_input.returnPressed.connect(self._on_login_clicked)
        layout.addLayout(field('username', self.tr('User name'), self.username_input))
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.returnPressed.connect(self._on_login_clicked)
        layout.addLayout(field('password', self.tr('Password'), self.password_input))
        self.login_btn = button('log_in', self.tr('Log in'), 'log-in', 'primary', is_large=True)
        self.login_btn.clicked.connect(self._on_login_clicked)
        layout.addWidget(self.login_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.normal_status = Message()
        layout.addWidget(self.normal_status)
        return fields

    def _build_sso_fields(self) -> QWidget:
        fields, layout = self._new_fields()
        self.sso_open_btn = button(
            'open_login_page', self.tr('Open the login page'), 'log-in', 'primary', is_large=True
        )
        self.sso_open_btn.clicked.connect(self._on_sso_open_clicked)
        layout.addWidget(self.sso_open_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.sso_status = Message()
        layout.addWidget(self.sso_status)
        return fields

    def _build_token_fields(self) -> QWidget:
        fields, layout = self._new_fields()
        self.token_input = QLineEdit()
        self.token_input.setPlaceholderText(self.tr('Paste your Moodle token here'))
        self.token_input.returnPressed.connect(self._on_token_login_clicked)
        layout.addLayout(field('token', self.tr('Token'), self.token_input))
        self.private_token_input = QLineEdit()
        self.private_token_input.setPlaceholderText(self.tr('Optional'))
        self.private_token_input.returnPressed.connect(self._on_token_login_clicked)
        layout.addLayout(field('private_token', self.tr('Private token'), self.private_token_input))
        self.token_login_btn = button('save_token', self.tr('Save token'), 'key-round', 'primary', is_large=True)
        self.token_login_btn.clicked.connect(self._on_token_login_clicked)
        layout.addWidget(self.token_login_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.token_status = Message()
        layout.addWidget(self.token_status)
        return fields

    @staticmethod
    def _new_fields() -> tuple[QWidget, QVBoxLayout]:
        fields = QWidget()
        layout = QVBoxLayout(fields)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE)
        return fields, layout

    def _build_browser_view(self) -> QWidget:
        view = QWidget()
        layout = QVBoxLayout(view)
        layout.setContentsMargins(SPACE, SPACE, SPACE, SPACE)
        row = QHBoxLayout()
        self.sso_back_btn = button('back', self.tr('Back'), 'arrow-left')
        self.sso_back_btn.setShortcut(QKeySequence(Qt.Key.Key_Escape))
        self.sso_back_btn.clicked.connect(self._leave_browser)
        row.addWidget(self.sso_back_btn, 0, Qt.AlignmentFlag.AlignTop)
        self.browser_message = Message()
        row.addWidget(self.browser_message, 1)
        layout.addLayout(row)
        self._sso_webview = None
        self._sso_webview_container = QVBoxLayout()
        layout.addLayout(self._sso_webview_container, 1)
        return view

    def _choose_method(self, method: str) -> None:
        self.login_methods[method].radio.setChecked(True)

    def _show_fields_of(self, method: str) -> None:
        for name, card in self.login_methods.items():
            card.set_chosen(name == method)
        for name, fields in self._fields.items():
            fields.setVisible(name == method)

    def _on_return_pressed(self) -> None:
        if self.login_methods['sso'].radio.isChecked():
            self._on_sso_open_clicked()
        elif self.login_methods['normal'].radio.isChecked():
            self._on_login_clicked()
        else:
            self._on_token_login_clicked()

    def show_logged_out(self) -> None:
        self.password_input.clear()
        self.token_input.clear()
        self.private_token_input.clear()
        for message in (self.address_status, self.normal_status, self.sso_status, self.token_status):
            message.clear()
        self.logged_out_message.show_text(self.tr('You are logged out.'))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # The form needs the width more than the welcome does, also with a large font.
        letters = self.width() // self.fontMetrics().averageCharWidth()
        self._welcome.setVisible(letters > _LETTERS_WITH_WELCOME)
        beside = SPACE_BESIDE_THE_LOGIN if letters > _LETTERS_WITH_MUCH_ROOM else SPACE_BESIDE_A_PAGE
        self._form.content.setContentsMargins(beside, SPACE_LARGE, beside, SPACE_LARGE)

    def _prefill_url(self) -> None:
        """Pre-fill Moodle URL fields from existing config."""
        try:
            self.config.load()
            moodle_url = self.config.get_moodle_URL()
            url_str = moodle_url.url_base
            self.url_input.setText(url_str)
        except (ConfigHelper.NoConfigError, ValueError):
            pass

    def _parse_moodle_url(self, url_text: str) -> MoodleURL:
        """Parse a URL string into a MoodleURL object."""
        url_text = url_text.strip()
        if not url_text:
            raise ValueError(self.tr('Enter the address of your Moodle.'))
        if not re.match(r'[a-z][a-z0-9+.-]*://', url_text, re.IGNORECASE):
            url_text = 'https://' + url_text

        try:
            return MoodleService.parse_moodle_url(url_text)
        except ValueError:
            raise ValueError(self.tr('This is not an address of a Moodle. Copy it from your browser.')) from None

    def _read_address(self) -> MoodleURL | None:
        "The address of the first field. None if it can not be used, and the page says why."
        try:
            moodle_url = self._parse_moodle_url(self.url_input.text())
        except ValueError as error:
            self._show_error(self.address_status, str(error), self.url_input)
            return None
        self.address_status.clear()
        return moodle_url

    def _show_error(self, message: Message, text: str, field_to_correct: QWidget) -> None:
        message.show_text(text, 'error')
        field_to_correct.setFocus()
        self._form.follow(field_to_correct, until=message)

    # --- Normal Login ---

    def _on_login_clicked(self) -> None:
        """Handle normal login button click."""
        # Enter in a field does not look at the disabled button.
        if not self.login_btn.isEnabled():
            return
        moodle_url = self._read_address()
        if moodle_url is None:
            return

        username = self.username_input.text().strip()
        password = self.password_input.text()

        if not username or not password:
            empty_field = self.password_input if username else self.username_input
            self._show_error(self.normal_status, self.tr('Enter your user name and your password.'), empty_field)
            return

        self._show_running_login(True)
        self.normal_status.show_text(self.tr('Logging in...'), 'info')

        self._workers.start(
            LoginWorker(self.config, self.opts, moodle_url, username, password),
            {
                'login_successful': self._on_worker_login_success,
                'login_rejected': self._on_login_rejected,
                'connection_failed': self._on_connection_failed,
                'apps_refused': self._on_apps_refused,
                'moodle_has_problem': self._on_moodle_has_problem,
                'login_failed': self._on_worker_login_failed,
                'error_occurred': self._on_worker_login_failed,
            },
        )

    def _show_running_login(self, is_running: bool) -> None:
        "Two logins at the same time would replace each other's token, so the other ways wait."
        self.login_btn.setEnabled(not is_running)
        self.login_btn.setText(self.tr('Logging in...') if is_running else self.tr('Log in'))
        for card in self.login_methods.values():
            card.setEnabled(not is_running)
        if is_running:
            self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        else:
            self.unsetCursor()

    def _on_worker_login_success(self) -> None:
        """Handle successful normal login."""
        self._show_running_login(False)
        self.normal_status.clear()
        self.password_input.clear()
        self.login_successful.emit()

    def _on_login_rejected(self) -> None:
        self._end_failed_login(
            self.tr(
                'Moodle does not know this combination of user name and password. If you normally see a page of your'
                ' university, choose that way above.'
            ),
            self.password_input,
        )

    def _on_connection_failed(self, error_msg: str) -> None:
        self._end_failed_login(
            self.tr('Moodle can not be reached. Check the address and your internet connection.\n{}').format(error_msg),
            self.url_input,
        )

    def _on_apps_refused(self, error_msg: str) -> None:
        self._end_failed_login(
            self.tr('This address does not answer like a Moodle that allows apps. Check the address.\n{}').format(
                error_msg
            ),
            self.url_input,
        )

    def _on_moodle_has_problem(self, error_msg: str) -> None:
        self._end_failed_login(
            self.tr('Moodle has a problem at the moment. Try again later.\n{}').format(error_msg), self.login_btn
        )

    def _on_worker_login_failed(self, error_msg: str) -> None:
        self._end_failed_login(self.tr('The login did not work: {}').format(error_msg), self.password_input)

    def _end_failed_login(self, text: str, field_to_correct: QWidget) -> None:
        self._show_running_login(False)
        self._show_error(self.normal_status, text, field_to_correct)
        self.login_failed.emit(text)

    # --- Token Login ---

    def _on_token_login_clicked(self) -> None:
        """Handle token-based login."""
        moodle_url = self._read_address()
        if moodle_url is None:
            return

        token = self.token_input.text().strip()
        if not token:
            self._show_error(self.token_status, self.tr('Enter a token.'), self.token_input)
            return

        private_token = self.private_token_input.text().strip() or None

        self.token_login_btn.setEnabled(False)
        self.token_login_btn.setText(self.tr('Saving...'))
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))

        try:
            save_login(Session(self.opts, self.config), moodle_url, token, private_token)
            self.login_successful.emit()
        except Exception as e:
            self.token_status.show_text(self.tr('The token could not be saved: {}').format(describe_error(e)), 'error')
        finally:
            self.token_login_btn.setEnabled(True)
            self.token_login_btn.setText(self.tr('Save token'))
            self.unsetCursor()

    # --- SSO ---

    def _on_sso_load_finished(self, ok: bool) -> None:
        """Handle page load completion. Avoids overwriting status after token receipt."""
        logging.debug('SSO loadFinished: ok=%s, token_received=%s', ok, self._sso_token_received)
        if self._sso_token_received:
            return  # Don't overwrite "Token received, verifying..." status
        if ok:
            # If this is our scheme handler page, try JS extraction
            if self._sso_page is not None:
                self._sso_page.runJavaScript(
                    "window.location.href",
                    self._on_js_location_result,
                )
            self._explain_browser()
        else:
            self.browser_message.show_text(
                self.tr(
                    'The page did not load, or this Moodle does not offer this way. If the login does not appear,'
                    ' go back, check the address or choose user name and password.'
                ),
                'warning',
            )

    def _explain_browser(self) -> None:
        self.browser_message.show_text(
            self.tr('Log in on the page of your university. Moodle-DL continues by itself.'), 'info'
        )

    def _on_sso_open_clicked(self) -> None:
        """Open the SSO login page in an embedded browser."""
        moodle_url = self._read_address()
        if moodle_url is None:
            return

        self._sso_moodle_url = moodle_url
        self._sso_token_received = False
        passport = secrets.token_hex(16)
        sso_url = (
            f'{moodle_url.url_base}admin/tool/mobile/launch.php'
            f'?service=moodle_mobile_app&passport={passport}&urlscheme=moodledl'
        )
        logging.debug('Opening the SSO login of %s', describe_address(moodle_url.url_base))

        self.sso_open_btn.setEnabled(False)
        self.sso_open_btn.setText(self.tr('Opening...'))
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))

        try:
            from PySide6.QtWebEngineCore import QWebEngineProfile
            from PySide6.QtWebEngineWidgets import QWebEngineView

            if _SSOInterceptPage is None:
                raise ImportError('_SSOInterceptPage not available')

            self._cleanup_sso_webview()

            self._sso_profile = QWebEngineProfile('moodledl_sso', self)

            self._sso_scheme_handler = _SSOSchemeHandler(self._sso_profile)
            self._sso_scheme_handler.token_received.connect(self._on_sso_token_received)
            self._sso_profile.installUrlSchemeHandler(b"moodledl", self._sso_scheme_handler)

            self._sso_page = _SSOInterceptPage(self._sso_profile, self)
            self._sso_page.token_received.connect(self._on_sso_token_received)

            self._sso_webview = QWebEngineView()
            self._sso_webview.setPage(self._sso_page)
            self._sso_webview.setAccessibleName(self.tr('Login page of your university'))
            self._sso_webview_container.addWidget(self._sso_webview)

            self.sso_status.clear()
            self._views.setCurrentIndex(1)
            self._sso_webview.setFocus()
            self.browser_message.show_text(self.tr('The login page is loading...'), 'info')
            # Connect loadFinished AFTER setUrl to skip the about:blank signal
            self._sso_webview.setUrl(QUrl(sso_url))
            self._sso_page.loadFinished.connect(self._on_sso_load_finished)
            self._sso_page.titleChanged.connect(self._on_sso_title_changed)

        except ImportError:
            self.sso_status.show_text(
                self.tr('This way needs PySide6-WebEngine, which is not installed. Install it, or choose another way.'),
                'error',
            )
            logging.warning('PySide6-WebEngine not available for SSO')
        finally:
            self.sso_open_btn.setEnabled(True)
            self.sso_open_btn.setText(self.tr('Open the login page'))
            self.unsetCursor()

    def _on_sso_title_changed(self, title: str) -> None:
        """Check page title for SSO token data."""
        if title and 'token=' in title:
            logging.info('SSO answer received through the page title')
            self._on_sso_token_received(title)

    def _on_js_location_result(self, href) -> None:
        """Handle JavaScript location.href result for SSO token extraction."""
        if self._sso_token_received or not href:
            return
        href = str(href)
        if 'token=' in href:
            logging.info('SSO answer received through JavaScript')
            self._on_sso_token_received(href)

    def _on_sso_token_received(self, callback_url: str) -> None:
        """Process a received SSO callback URL."""
        if self._sso_token_received:
            return
        if not callback_url or 'token=' not in callback_url:
            logging.warning('SSO answer received, but it contains no token')
            return
        self._sso_token_received = True
        self.browser_message.show_text(self.tr('Logged in. Moodle-DL checks the answer...'), 'info')
        # The tokens are about to be saved, so there is no way back any more.
        self.sso_back_btn.setEnabled(False)
        self._workers.start(
            SSOTokenWorker(self.config, self.opts, self._sso_moodle_url, callback_url),
            {
                'login_successful': self._on_sso_login_success,
                'login_failed': self._on_sso_login_failed,
                'error_occurred': self._on_sso_login_failed,
            },
        )

    def _leave_browser(self) -> None:
        self._cleanup_sso_webview()
        self._views.setCurrentIndex(0)
        self.sso_back_btn.setEnabled(True)

    def cleanup(self) -> None:
        """Public cleanup method. Call before the application exits."""
        self._cleanup_sso_webview()

    def _cleanup_sso_webview(self) -> None:
        """Remove and clean up the SSO web view, page, handler, and profile.

        Destruction order matters: the page must be deleted before the profile,
        otherwise Qt emits "Release of profile requested but WebEnginePage
        still not deleted."
        """
        from PySide6.QtWidgets import QApplication

        if self._sso_page is not None:
            try:
                self._sso_page.loadFinished.disconnect()
                self._sso_page.titleChanged.disconnect()
                self._sso_page.token_received.disconnect()
            except RuntimeError:
                pass

        if self._sso_scheme_handler is not None:
            try:
                self._sso_scheme_handler.token_received.disconnect()
            except RuntimeError:
                pass

        if self._sso_webview is not None:
            self._sso_webview_container.removeWidget(self._sso_webview)
            self._sso_webview.setPage(None)
            self._sso_webview.deleteLater()
            self._sso_webview = None

        if self._sso_page is not None:
            self._sso_page.deleteLater()
            self._sso_page = None

        if self._sso_scheme_handler is not None and self._sso_profile is not None:
            self._sso_profile.removeUrlSchemeHandler(self._sso_scheme_handler)

        if self._sso_scheme_handler is not None:
            self._sso_scheme_handler.deleteLater()
            self._sso_scheme_handler = None

        if self._sso_profile is not None:
            self._sso_profile.deleteLater()
            self._sso_profile = None

        QApplication.processEvents()

    def _on_sso_login_success(self) -> None:
        self._leave_browser()
        self.login_successful.emit()

    def _on_sso_login_failed(self, error_msg: str) -> None:
        self._leave_browser()
        self.sso_status.show_text(self.tr('The login did not work: {}').format(error_msg), 'error')
        self.login_failed.emit(error_msg)
