import logging
import sqlite3
from dataclasses import replace
from functools import partial

import shiboken6
from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMainWindow, QStackedWidget, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.config_reading import UnreadableSettingError
from moodle_dl.core.errors import LoginNeededError
from moodle_dl.core.login import log_out
from moodle_dl.core.moved_folder import UnreadableDatabaseError, find_move
from moodle_dl.core.session import Session
from moodle_dl.error_text import describe_error
from moodle_dl.gui.dialogs import run_dialog
from moodle_dl.gui.dialogs.confirm import confirm, offer_to_try_again, tell
from moodle_dl.gui.gui_settings import open_gui_settings
from moodle_dl.gui.i18n import key_text, language_of_system
from moodle_dl.gui.pages.config_page import ConfigPage
from moodle_dl.gui.pages.download_page import DownloadPage
from moodle_dl.gui.pages.login_page import LoginPage
from moodle_dl.gui.pages.notifications_page import NotificationsPage
from moodle_dl.gui.pages.settings_page import SettingsPage
from moodle_dl.gui.restart import start_moodle_dl_again
from moodle_dl.gui.theme import current_theme
from moodle_dl.gui.unsaved_changes import (
    LeavingWords,
    PlaceWithChanges,
    settle_changes,
    words_for_closing,
    words_for_leaving,
)
from moodle_dl.gui.updates import Updates
from moodle_dl.gui.widgets.page_scroll import PageScroll
from moodle_dl.gui.widgets.side_navigation import SideNavigation
from moodle_dl.gui.widgets.switched_off_message import SwitchedOffNotice
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import AsyncWorker
from moodle_dl.run_options import use_saved_run_options
from moodle_dl.version import __version__

# In a narrower window the navigation shows only its icons.
_LETTERS_WITH_NAMES = 85
# If another program stops the shutdown of the computer, Qt does not tell it.
_MILLISECONDS_UNTIL_A_SHUTDOWN_IS_OVER = 60_000


class MainWindow(QMainWindow):
    # From now on this window is no longer there for others.
    closing = Signal()
    # It has not closed after all.
    stays_open = Signal()

    PAGE_LOGIN = 0
    PAGE_CONFIG = 1
    PAGE_DOWNLOAD = 2
    PAGE_SETTINGS = 3
    PAGE_NOTIFICATIONS = 4

    can_switch_folder = False

    def __init__(self, opts) -> None:
        super().__init__()

        self.setWindowTitle(f'Moodle-DL v{__version__}')
        # A screen of 1920 x 1080 at 200 % has room for 960 x 540.
        self.setMinimumSize(640, 460)
        self.resize(1080, 720)

        # Restore window geometry
        self._settings = open_gui_settings()
        geometry = self._settings.value('window/geometry')
        if geometry is not None:
            self.restoreGeometry(geometry)

        # They belong to this computer, so they go on when the folder is switched.
        self.updates = Updates(self)
        self.updates.changed.connect(self._show_hint_about_updates)

        # Everything that belongs to the open folder. DesktopWindow has pages for the time without a folder.
        self._view_of_folder: QWidget | None = None
        # The user has been asked already, or nobody can be asked.
        self._closes_without_question = False
        QApplication.instance().commitDataRequest.connect(
            self._on_end_of_the_session, Qt.ConnectionType.DirectConnection
        )
        # A click on the navigation takes the focus before the page can ask.
        self._focus_before_the_click: QWidget | None = None
        self._views = QStackedWidget()
        self.setCentralWidget(self._views)
        QApplication.instance().focusChanged.connect(self._show_focused_widget)
        if opts.path is not None:
            self._show_folder(opts)

    def _show_folder(self, opts) -> None:
        "All pages are new, so nothing of the last folder stays."
        self._leave_folder()
        self.opts = opts
        self.config = ConfigHelper(opts)
        # At once, so that no page goes on with a weaker check of the connection that is withdrawn in the file.
        self.config.on_damaged_file_replaced = partial(use_saved_run_options, opts, self.config)
        self._logged_in = False
        self._setup_ui()
        self._try_auto_login()
        self.switched_off_notice.show_at_the_start(self._logged_in)

    def _setup_ui(self) -> None:
        self._view_of_folder = QWidget()
        layout = QHBoxLayout(self._view_of_folder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.stack = QStackedWidget()

        self.login_page = LoginPage(self.config, self.opts, self.can_switch_folder)
        self.config_page = ConfigPage(self.config, self.opts)
        self.download_page = DownloadPage(self.config, self.opts, self.updates)
        self.settings_page = SettingsPage(self.config, self.opts, self.updates, self.can_switch_folder)
        self.notifications_page = NotificationsPage(self.config, self.opts)

        # In the order of PAGE_LOGIN and the other indexes
        self.stack.addWidget(self.login_page)
        for page in (self.config_page, self.download_page, self.settings_page, self.notifications_page):
            self.stack.addWidget(PageScroll(page))
        self._places_with_changes: dict[int, PlaceWithChanges] = {
            self.PAGE_CONFIG: self.config_page,
            self.PAGE_SETTINGS: self.settings_page,
            self.PAGE_NOTIFICATIONS: self.notifications_page,
        }

        self.act_config = self._page_action('courses', self.tr('Courses'), 2, self.PAGE_CONFIG)
        self.act_download = self._page_action('download', self.tr('Download'), 1, self.PAGE_DOWNLOAD)
        self.act_settings = self._page_action('settings', self.tr('Settings'), 3, self.PAGE_SETTINGS)
        self.act_notifications = self._page_action(
            'notifications', self.tr('Notifications'), 4, self.PAGE_NOTIFICATIONS
        )
        self._page_actions = {
            self.PAGE_DOWNLOAD: self.act_download,
            self.PAGE_CONFIG: self.act_config,
            self.PAGE_SETTINGS: self.act_settings,
            self.PAGE_NOTIFICATIONS: self.act_notifications,
        }

        self.act_missing_files = self._action('missing_files', self.tr('Missing files'), self._on_missing_files)
        self.act_missing_files.setToolTip(
            self.tr('Files that Moodle-DL downloaded before, but that are no longer in your folder.')
        )
        self.act_old_files = self._action('outdated_copies', self.tr('Outdated copies'), self._on_old_files)
        self.act_old_files.setToolTip(self.tr('Old versions of files that a newer one replaced.'))
        self.act_new_update = self._action('new_update', self.tr('New update'), self._on_new_update)
        self.act_new_update.setToolTip(self.tr('Opens the updates in the settings.'))
        self.act_logout = self._action('log_out', self.tr('Log out'), self._on_logout)

        self.navigation = SideNavigation()
        for action, icon in (
            (self.act_download, 'download'),
            (self.act_config, 'graduation-cap'),
            (self.act_settings, 'settings'),
            (self.act_notifications, 'bell'),
        ):
            self.navigation.add_entry(action, icon)
        self.navigation.add_heading(self.tr('Clean up'))
        self.navigation.add_entry(self.act_missing_files, 'file-question')
        self.navigation.add_entry(self.act_old_files, 'history')
        self.navigation.add_stretch()
        self.navigation.add_entry(self.act_new_update, 'refresh-cw', self.act_new_update.toolTip())
        self.navigation.add_entry(self.act_logout, 'log-out')
        layout.addWidget(self.navigation)
        layout.addWidget(self.stack, 1)
        self._views.addWidget(self._view_of_folder)
        self._views.setCurrentWidget(self._view_of_folder)
        self._fit_navigation()
        self._set_logged_in(False)

        # Wire signals
        self.login_page.login_successful.connect(self._on_login_success)
        self.login_page.back_to_files_wanted.connect(self._on_back_to_files)
        self.login_page.login_failed.connect(lambda error: logging.error('Login failed: %s', error))
        for page in (self.download_page, self.config_page):
            page.login_needed_message.new_login_wanted.connect(self._on_new_login_wanted)
        self.download_page.course_choice_wanted.connect(self._on_course_choice_wanted)
        self.download_page.public_course_wanted.connect(self._on_public_course_wanted)
        self.download_page.course_options_wanted.connect(self._on_course_options_wanted)
        self.download_page.setting_wanted.connect(self._on_setting_wanted)
        self.switched_off_notice = SwitchedOffNotice(
            self._view_of_folder,
            self.config,
            {
                self.download_page.panel: self.download_page.switched_off_message,
                self.config_page: self.config_page.switched_off_message,
                self.settings_page: self.settings_page.switched_off_message,
                self.notifications_page: self.notifications_page.switched_off_message,
            },
            self.login_page.address_step.switched_off_message,
        )
        # Parts of this page and the windows above it save on their own while it has unsaved ticks.
        self.switched_off_notice.changed.connect(
            self.config_page.show_options_changed_elsewhere, Qt.ConnectionType.QueuedConnection
        )
        self.switched_off_notice.changed.connect(
            self.settings_page.show_permissions_changed_elsewhere, Qt.ConnectionType.QueuedConnection
        )
        for page in (self.download_page, self.config_page, self.settings_page, self.notifications_page):
            page.switched_off_message.options_wanted.connect(self._on_switched_off_option_wanted)
            page.switched_off_message.settings_wanted.connect(self._on_connection_settings_wanted)
        self.login_page.config_change_found.connect(self.download_page.invalidate)
        self.config_page.config_saved.connect(self.download_page.invalidate)
        self.settings_page.config_saved.connect(self.download_page.invalidate)
        self.config_page.config_saved.connect(self._show_hint_about_updates)
        for buttons in (self.download_page.update_message.buttons, self.settings_page.updates_section.update_buttons):
            buttons.restart_btn.clicked.connect(self._on_restart)
        self._show_hint_about_updates()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._view_of_folder is not None:
            self._fit_navigation()

    def _fit_navigation(self) -> None:
        are_names_shown = self.width() > _LETTERS_WITH_NAMES * self.fontMetrics().averageCharWidth()
        self.navigation.show_names(are_names_shown, self.width())

    def event(self, event) -> bool:
        # Not with an event filter of the application: Python would see every event of the web view, and crash.
        if event.type() == QEvent.Type.ApplicationFontChange:
            current_theme().apply()
        return super().event(event)

    def _show_focused_widget(self, previous: QWidget | None, focused: QWidget | None) -> None:
        "Qt only scrolls to the next field while the focus stays inside one scroll area."
        if focused is None:
            return
        is_click = QApplication.mouseButtons() != Qt.MouseButton.NoButton
        if self._view_of_folder is not None and self.navigation.isAncestorOf(focused):
            self._focus_before_the_click = previous if is_click else None
        # A page that moves below the mouse would swallow the click.
        if is_click:
            return
        ancestor = focused.parentWidget()
        while ancestor is not None:
            if isinstance(ancestor, PageScroll) and ancestor.widget().isAncestorOf(focused):
                ancestor.follow(focused)
            ancestor = ancestor.parentWidget()

    def _action(self, object_name: str, name: str, on_triggered) -> QAction:
        action = QAction(name, self)
        action.setObjectName(object_name)
        action.triggered.connect(lambda _checked: on_triggered())
        self.addAction(action)
        return action

    def _page_action(self, object_name: str, name: str, number: int, page_index: int) -> QAction:
        "`number` is the place in the navigation, and with Alt the shortcut."
        action = self._action(object_name, name, lambda: self._go_to(page_index))
        shortcut = f'Alt+{number}'
        action.setShortcut(QKeySequence(shortcut))
        action.setToolTip(f'{name} ({key_text(shortcut)})')
        return action

    def _try_auto_login(self) -> None:
        """If a valid config already exists, skip login."""
        try:
            self.config.load()
            token = self.config.get_token()
            if token:
                self.config.remember_system_language(language_of_system())
                self._set_logged_in(True)
                self._navigate(self.PAGE_DOWNLOAD)
                return
        except ConfigHelper.NoConfigError as error:
            if self.config.is_present():
                tell(
                    self,
                    self.tr('Your settings cannot be read'),
                    self.tr(
                        'If you log in, new settings are created. The old file is kept as a copy next to config.json.'
                    ),
                    details=str(error),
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
        if self.login_page.is_login_again and not self.login_page.has_account_changed:
            self._set_logged_in(True)
            self._show_page(self.PAGE_DOWNLOAD)
            self.config_page.login_needed_message.clear()
            self.download_page.scan_after_login()
            return
        if self.login_page.is_login_again:
            self._forget_account()
        self._set_logged_in(True)
        self._navigate(self.PAGE_CONFIG)

    def _forget_account(self) -> None:
        self.download_page.log_out()
        self.config_page.forget_courses()

    def _on_new_login_wanted(self, reason: LoginNeededError) -> None:
        if self._may_leave_page():
            self.ask_for_new_login(reason)

    def ask_for_new_login(self, reason: LoginNeededError) -> None:
        "The saved login stays until the new one is saved, and the pages keep what they show."
        self._set_logged_in(False)
        self._navigate(self.PAGE_LOGIN)
        self.login_page.log_in_again(reason)

    def _on_back_to_files(self) -> None:
        "Without a scan, which would only fail again and replace the list."
        self._set_logged_in(True)
        self._show_page(self.PAGE_DOWNLOAD)

    def _set_logged_in(self, is_logged_in: bool) -> None:
        "Without a login there is only the login page."
        self._logged_in = is_logged_in
        self.navigation.setVisible(is_logged_in)
        self._enable_actions()
        self._show_hint_about_updates()
        if is_logged_in:
            self.updates.look_once_a_week()

    def _show_hint_about_updates(self) -> None:
        if self._view_of_folder is None:
            return
        are_videos_chosen = self.config.get_download_linked_files() or bool(self.config.get_view_logging_mods())
        is_shown = self.updates.is_hint_wanted(are_videos_chosen)
        self.navigation.show_entry(self.act_new_update, is_shown)
        self.settings_page.updates_section.show_hint(is_shown)

    def _on_new_update(self) -> None:
        if self._go_to(self.PAGE_SETTINGS):
            self.settings_page.show_updates()

    def _on_restart(self) -> None:
        if not self._is_restart_wanted():
            return
        self._closes_without_question = True
        # Before the start, because the new window would find this one and bring it to the front.
        self.closing.emit()
        if start_moodle_dl_again():
            self.close()
            return
        self._closes_without_question = False
        self.stays_open.emit()
        tell(
            self,
            self.tr('Moodle-DL could not restart'),
            self.tr('Close it and open it again. Then it uses the update.'),
        )

    def _is_restart_wanted(self) -> bool:
        words = replace(words_for_closing(), leave=self.tr('Restart without saving'), save=self.tr('Save and restart'))
        if not self.download_page.is_downloading:
            return self._may_leave_page(words)
        return self._confirm_with_changes(
            words,
            self.tr('Restart Moodle-DL?'),
            self.tr('Running downloads are cancelled. The next scan finds the missing files again.'),
            keep=self.tr('Not now'),
            action=self.tr('Restart'),
            icon='refresh-cw',
        )

    def _confirm_with_changes(
        self, words: LeavingWords, title: str, text: str, keep: str, action: str, icon: str
    ) -> bool:
        "One question, also if something is unsaved."
        place = self._open_place()
        if place is not None and place.has_unsaved_changes():
            return self._may_leave_page(replace(words, title=title, text=text, keep=keep))
        return confirm(self, title, text, action=action, icon=icon, keep=keep)

    def _enable_actions(self) -> None:
        for action in self.actions():
            action.setEnabled(self._are_actions_usable())

    def _are_actions_usable(self) -> bool:
        return self._logged_in

    def _show_page(self, page_index: int) -> None:
        self.stack.setCurrentIndex(page_index)
        self.navigation.show_current(self._page_actions.get(page_index))
        self.switched_off_notice.announce_if_new()

    def _open_place(self) -> PlaceWithChanges | None:
        return self._places_with_changes.get(self.stack.currentIndex())

    def _may_leave_page(self, words: LeavingWords | None = None) -> bool:
        place = self._open_place()
        if place is None or settle_changes(self, place, words or words_for_leaving()):
            return True
        before = self._focus_before_the_click
        focused = self.focusWidget()
        is_in_the_navigation = focused is not None and self.navigation.isAncestorOf(focused)
        if is_in_the_navigation and before is not None and shiboken6.isValid(before) and before.isVisible():
            before.setFocus()
        return False

    def _go_to(self, page_index: int) -> bool:
        "For the user. @return: Whether the page is open"
        place = self._open_place()
        if page_index == self.stack.currentIndex() and place is not None and place.has_unsaved_changes():
            return True
        if page_index != self.stack.currentIndex() and not self._may_leave_page():
            return False
        self._navigate(page_index)
        return True

    def _navigate(self, page_index: int) -> None:
        self._show_page(page_index)
        if page_index == self.PAGE_CONFIG:
            self.config_page.on_show()
        elif page_index == self.PAGE_DOWNLOAD:
            self.download_page.on_show()
        elif page_index == self.PAGE_SETTINGS:
            self.settings_page.on_show()
        elif page_index == self.PAGE_NOTIFICATIONS:
            self.notifications_page.on_show()

    def _on_course_choice_wanted(self) -> None:
        self._navigate(self.PAGE_CONFIG)
        self.config_page.show_course_choice()

    def _on_switched_off_option_wanted(self, key: str) -> None:
        if not self._go_to(self.PAGE_CONFIG):
            return
        if key:
            self.config_page.show_option(key)
        else:
            self.config_page.show_course_choice()

    def _on_connection_settings_wanted(self) -> None:
        if self._go_to(self.PAGE_SETTINGS):
            self.settings_page.show_connection()

    def _on_setting_wanted(self, key: str) -> None:
        if self._go_to(self.PAGE_SETTINGS):
            self.settings_page.show_setting(key)

    def _on_course_options_wanted(self, course_id: int, course_name: str) -> None:
        self.config_page.open_options_of_course(course_id, course_name)
        # The window of the course is open above any page, so the Download page does not notice that it is shown again.
        self.download_page.scan_if_outdated()

    def _on_public_course_wanted(self, course_id: int) -> None:
        self._navigate(self.PAGE_CONFIG)
        self.config_page.show_public_course(course_id)

    def _on_logout(self) -> None:
        """Log out: clear tokens, disable navigation, return to login page."""
        if not self._confirm_with_changes(
            replace(words_for_closing(), leave=self.tr('Log out without saving'), save=self.tr('Save and log out')),
            self.tr('Log out?'),
            self.tr('Running downloads are cancelled. Your files and settings stay on this computer.'),
            keep=self.tr('Stay logged in'),
            action=self.tr('Log out'),
            icon='log-out',
        ):
            return

        self.download_page.log_out()
        while (error := self._remove_login()) is not None:
            if not offer_to_try_again(
                self,
                self.tr('You are still logged in'),
                self.tr(
                    'Moodle-DL could not remove the login from this computer. Whoever can use your folder still gets'
                    ' into your Moodle account. Maybe the disk is full, another program is using the files, or you may'
                    ' not change anything in this folder.'
                ),
                describe_error(error),
                keep=self.tr('Stay logged in'),
                action=self.tr('Try again'),
                icon='log-out',
            ):
                return
        self.config_page.forget_courses()
        self._set_logged_in(False)
        self._navigate(self.PAGE_LOGIN)
        self.login_page.show_logged_out()

    def _remove_login(self) -> OSError | None:
        try:
            log_out(Session(self.opts, self.config))
        except OSError as error:
            return error
        return None

    def _on_missing_files(self) -> None:
        if self._asks_about_the_moved_folder():
            return
        from moodle_dl.gui.dialogs.missing_files_dialog import MissingFilesDialog

        dialog = MissingFilesDialog(self.config, self.opts, self)
        dialog.files_changed.connect(self.download_page.invalidate)
        run_dialog(dialog)
        # The dialog is open above any page, so the Download page does not notice that it is shown again.
        if self.stack.currentIndex() == self.PAGE_DOWNLOAD:
            self.download_page.scan_if_outdated()

    def _asks_about_the_moved_folder(self) -> bool:
        "Until the user has decided, the paths can lead to files of the other folder."
        try:
            move = find_move(Session(self.opts, self.config))
            if move is None or move.can_wait and self.download_page.keeps_old_paths:
                return False
        except (UnreadableDatabaseError, UnreadableSettingError) as error:
            logging.debug('No files are listed: %s', error)
        except sqlite3.Error:
            # The dialog reports it.
            return False
        if not self._may_leave_page():
            return True
        # The scan corrects the paths, asks, or says what can not be read.
        self.download_page.invalidate()
        self._navigate(self.PAGE_DOWNLOAD)
        return True

    def _on_old_files(self) -> None:
        if self._asks_about_the_moved_folder():
            return
        from moodle_dl.gui.dialogs.old_files_dialog import OldFilesDialog

        run_dialog(OldFilesDialog(self.config, self.opts, self))

    def closeEvent(self, event) -> None:
        """Save geometry, stop downloads, and clean up WebEngine on close."""
        if not self._closes_without_question and self._view_of_folder is not None:
            if not self._may_leave_page(words_for_closing()):
                event.ignore()
                return
        self.closing.emit()
        self._settings.setValue('window/geometry', self.saveGeometry())
        if self._view_of_folder is not None:
            self._stop_work()
        self.updates.stop()
        # Only at the end of the program: a silent worker does not tell that it has ended, and is never deleted.
        AsyncWorker.silence_running()
        super().closeEvent(event)

    def _on_end_of_the_session(self, _session_manager) -> None:
        "The computer shuts down or the user logs out of it. A question would hold that up."
        self._closes_without_question = True
        QTimer.singleShot(_MILLISECONDS_UNTIL_A_SHUTDOWN_IS_OVER, self._ask_again_when_closing)

    def _ask_again_when_closing(self) -> None:
        self._closes_without_question = False

    def _stop_work(self) -> None:
        "Everything ends as soon as possible, without waiting for it."
        # A download that has just ended sends its notifications in the next run.
        for slot in self.findChildren(WorkerSlot):
            if slot.parent() is not self.updates:
                slot.shut_down()
        self.download_page.stop_work()
        # Clean up SSO WebEngine resources to avoid profile/page teardown warning
        self.login_page.cleanup()

    def _leave_folder(self) -> None:
        if self._view_of_folder is None:
            return
        self._stop_work()
        for action in self.actions():
            self.removeAction(action)
            action.deleteLater()
        self._views.removeWidget(self._view_of_folder)
        self._view_of_folder.deleteLater()
        self._view_of_folder = None
