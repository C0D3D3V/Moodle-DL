import logging

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMainWindow, QMessageBox, QScrollArea, QStackedWidget, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.gui.dialogs.confirm import confirm
from moodle_dl.gui.gui_settings import open_gui_settings
from moodle_dl.gui.icon_loader import set_icon
from moodle_dl.gui.pages.config_page import ConfigPage
from moodle_dl.gui.pages.download_page import DownloadPage
from moodle_dl.gui.pages.login_page import LoginPage
from moodle_dl.gui.pages.notifications_page import NotificationsPage
from moodle_dl.gui.pages.settings_page import SettingsPage
from moodle_dl.gui.theme import SPACE, current_theme
from moodle_dl.gui.widgets.forms import scrollable
from moodle_dl.gui.widgets.side_navigation import SideNavigation
from moodle_dl.gui.workers import AsyncWorker
from moodle_dl.version import __version__

# In a narrower window the navigation shows only its icons.
_LETTERS_WITH_NAMES = 85


class MainWindow(QMainWindow):
    PAGE_LOGIN = 0
    PAGE_CONFIG = 1
    PAGE_DOWNLOAD = 2
    PAGE_SETTINGS = 3
    PAGE_NOTIFICATIONS = 4

    def __init__(self, opts) -> None:
        super().__init__()
        self.opts = opts
        self.config = ConfigHelper(opts)
        self._logged_in = False

        self.setWindowTitle(f'Moodle-DL v{__version__}')
        # A screen of 1920 x 1080 at 200 % has room for 960 x 540.
        self.setMinimumSize(640, 460)
        self.resize(1080, 720)

        # Restore window geometry
        self._settings = open_gui_settings()
        geometry = self._settings.value('window/geometry')
        if geometry is not None:
            self.restoreGeometry(geometry)

        self._setup_ui()
        QApplication.instance().focusChanged.connect(self._show_focused_widget)
        self._try_auto_login()

    def _setup_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.stack = QStackedWidget()

        self.login_page = LoginPage(self.config, self.opts)
        self.config_page = ConfigPage(self.config, self.opts)
        self.download_page = DownloadPage(self.config, self.opts)
        self.settings_page = SettingsPage(self.config, self.opts)
        self.notifications_page = NotificationsPage(self.config, self.opts)

        # In the order of PAGE_LOGIN and the other indexes
        self.stack.addWidget(self.login_page)
        for page in (self.config_page, self.download_page, self.settings_page, self.notifications_page):
            self.stack.addWidget(scrollable(page))

        self.act_config = self._page_action(self.tr('Courses'), 'graduation-cap', self.PAGE_CONFIG)
        self.act_download = self._page_action(self.tr('Download'), 'download', self.PAGE_DOWNLOAD)
        self.act_settings = self._page_action(self.tr('Settings'), 'settings', self.PAGE_SETTINGS)
        self.act_notifications = self._page_action(self.tr('Notifications'), 'bell', self.PAGE_NOTIFICATIONS)
        self._page_actions = {
            self.PAGE_DOWNLOAD: self.act_download,
            self.PAGE_CONFIG: self.act_config,
            self.PAGE_SETTINGS: self.act_settings,
            self.PAGE_NOTIFICATIONS: self.act_notifications,
        }

        self.act_manage_db = self._action(self.tr('Missing files'), 'file-question', self._on_manage_db)
        self.act_manage_db.setToolTip(
            self.tr('Files that Moodle-DL downloaded before, but that are no longer in your folder.')
        )
        self.act_old_files = self._action(self.tr('Outdated copies'), 'history', self._on_old_files)
        self.act_old_files.setToolTip(self.tr('Old versions of files that a newer one replaced.'))
        self.act_logout = self._action(self.tr('Log out'), 'log-out', self._on_logout)

        self.navigation = SideNavigation()
        for action in self._page_actions.values():
            self.navigation.add_entry(action)
        self.navigation.add_heading(self.tr('Clean up'))
        self.navigation.add_entry(self.act_manage_db)
        self.navigation.add_entry(self.act_old_files)
        self.navigation.add_stretch()
        self.navigation.add_entry(self.act_logout)
        layout.addWidget(self.navigation)
        layout.addWidget(self.stack, 1)
        self._set_logged_in(False)

        # Wire signals
        self.login_page.login_successful.connect(self._on_login_success)
        self.login_page.login_failed.connect(lambda error: logging.error('Login failed: %s', error))
        self.config_page.config_saved.connect(self.download_page.invalidate)
        self.settings_page.config_saved.connect(self.download_page.invalidate)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.navigation.show_names(self.width() > _LETTERS_WITH_NAMES * self.fontMetrics().averageCharWidth())

    def event(self, event) -> bool:
        # Not with an event filter of the application: Python would see every event of the web view, and crash.
        if event.type() == QEvent.Type.ApplicationFontChange:
            current_theme().apply()
        return super().event(event)

    @staticmethod
    def _show_focused_widget(_previous: QWidget | None, focused: QWidget | None) -> None:
        "Qt only scrolls to the next field while the focus stays inside one scroll area."
        # A page that moves below the mouse would swallow the click.
        if focused is not None and QApplication.mouseButtons() == Qt.MouseButton.NoButton:
            # The page can still change, for example because a message appears.
            QTimer.singleShot(0, focused, lambda: MainWindow._scroll_to(focused))

    @staticmethod
    def _scroll_to(focused: QWidget) -> None:
        ancestor = focused.parentWidget()
        while ancestor is not None:
            if isinstance(ancestor, QScrollArea) and ancestor.widget().isAncestorOf(focused):
                ancestor.ensureWidgetVisible(focused, 0, SPACE)
            ancestor = ancestor.parentWidget()

    def _action(self, name: str, icon: str, on_triggered) -> QAction:
        action = QAction(name, self)
        set_icon(action, icon)
        action.triggered.connect(lambda _checked: on_triggered())
        self.addAction(action)
        return action

    def _page_action(self, name: str, icon: str, page_index: int) -> QAction:
        action = self._action(name, icon, lambda: self._navigate(page_index))
        action.setCheckable(True)
        action.setShortcut(QKeySequence(f'Alt+{page_index + 1}'))
        action.setToolTip(f'{name} ({action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)})')
        return action

    def _try_auto_login(self) -> None:
        """If a valid config already exists, skip login."""
        try:
            self.config.load()
            token = self.config.get_token()
            if token:
                self._set_logged_in(True)
                self._navigate(self.PAGE_DOWNLOAD)
                return
        except ConfigHelper.NoConfigError as error:
            if self.config.is_present():
                QMessageBox.warning(
                    self,
                    self.tr('Your settings cannot be read'),
                    self.tr(
                        'If you log in, new settings are created. The old file is kept as a copy next to'
                        ' config.json.\n\n{}'
                    ).format(error),
                )
        except ValueError:
            pass

    def _on_login_success(self) -> None:
        """Handle successful login from any login method."""
        logging.info('Login successful')
        # Reload config after login saved tokens
        try:
            self.config.load()
        except ConfigHelper.NoConfigError:
            pass
        self._set_logged_in(True)
        self._navigate(self.PAGE_CONFIG)

    def _set_logged_in(self, is_logged_in: bool) -> None:
        "Without a login there is only the login page."
        self._logged_in = is_logged_in
        for action in (*self._page_actions.values(), self.act_manage_db, self.act_old_files, self.act_logout):
            action.setEnabled(is_logged_in)
        self.navigation.setVisible(is_logged_in)

    def _navigate(self, page_index: int) -> None:
        self.stack.setCurrentIndex(page_index)
        for index, action in self._page_actions.items():
            action.setChecked(index == page_index)

        if page_index == self.PAGE_CONFIG:
            self.config_page.on_show()
        elif page_index == self.PAGE_DOWNLOAD:
            self.download_page.on_show()
        elif page_index == self.PAGE_SETTINGS:
            self.settings_page.on_show()
        elif page_index == self.PAGE_NOTIFICATIONS:
            self.notifications_page.on_show()

    def _on_logout(self) -> None:
        """Log out: clear tokens, disable navigation, return to login page."""
        if not confirm(
            self,
            self.tr('Log out?'),
            self.tr('Running downloads are cancelled. Your files and settings stay on this computer.'),
            action=self.tr('Log out'),
            keep=self.tr('Stay logged in'),
        ):
            return

        self.download_page.log_out()
        self.config_page.forget_courses()
        self.config.remove_property('token')
        self.config.remove_property('privatetoken')
        self._set_logged_in(False)
        self._navigate(self.PAGE_LOGIN)
        self.login_page.show_logged_out()

    def _on_manage_db(self) -> None:
        """Open the database management dialog."""
        from moodle_dl.gui.dialogs.database_dialog import DatabaseManagementDialog

        dialog = DatabaseManagementDialog(self.config, self.opts, self)
        dialog.exec()

    def _on_old_files(self) -> None:
        """Open the old files dialog."""
        from moodle_dl.gui.dialogs.old_files_dialog import OldFilesDialog

        dialog = OldFilesDialog(self.config, self.opts, self)
        dialog.exec()

    def closeEvent(self, event) -> None:
        """Save geometry, stop downloads, and clean up WebEngine on close."""
        self._settings.setValue('window/geometry', self.saveGeometry())
        AsyncWorker.silence_running()
        self.download_page.cancel_all()
        # Clean up SSO WebEngine resources to avoid profile/page teardown warning
        self.login_page.cleanup()
        super().closeEvent(event)
