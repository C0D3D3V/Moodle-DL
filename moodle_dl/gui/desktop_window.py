import logging
import sys
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.core.folder_choice import (
    FolderOfTheProgramError,
    FolderState,
    is_in_use,
    look_at_last_folder,
    prepare_folder,
)
from moodle_dl.core.session import Session
from moodle_dl.gui.dialogs.confirm import confirm, tell
from moodle_dl.gui.folder_memory import FolderMemory
from moodle_dl.gui.i18n import install_translators
from moodle_dl.gui.main_window import MainWindow
from moodle_dl.gui.one_window import SECONDS_TO_ANSWER, Window, WindowOfAFolder, bring_to_front
from moodle_dl.gui.pages.folder_page import FolderPage, LostFolderPage, Purpose, ask_for_folder
from moodle_dl.language import SYSTEM_LANGUAGE
from moodle_dl.logging_setup import log_environment, set_log_verbosity


class DesktopWindow(MainWindow):
    """
    The window of a program that starts with a double click. It asks once for its folder, opens it at every start, and
    can switch to another one. A start from the terminal names its folder and opens a MainWindow.
    """

    can_switch_folder = True

    def __init__(self, opts, memory: FolderMemory, place: WindowOfAFolder) -> None:
        """
        @param opts: Without a path. They count for every folder, except for the allowed servers without encryption.
        @param place: Already belongs to the last folder of the memory, or to no folder.
        """
        super().__init__(opts)
        self._opts_without_folder = opts
        self._memory = memory
        self._place = place
        self._language = SYSTEM_LANGUAGE
        self._folder_page: QWidget | None = None
        self._pressed_button: QPushButton | None = None
        # Before anything else, because a message about damaged settings can already open here.
        place.answer_calls(lambda: bring_to_front(self))
        self._open_last_folder()

    def _open_last_folder(self) -> None:
        last = self._memory.last()
        if last is None:
            page = FolderPage(Purpose.FIRST_START)
            page.folder_wanted.connect(self._open_chosen_folder)
            self._show_folder_page(page)
            return
        state = look_at_last_folder(Path(last.path), last.was_in_use)
        if state is FolderState.USABLE:
            self._open_folder(Path(last.path))
        else:
            self._show_lost_folder(last.path, state)

    def _show_lost_folder(self, path: str, state: FolderState) -> None:
        page = LostFolderPage(path, state)
        page.try_again_wanted.connect(self._try_last_folder_again)
        page.other_folder_wanted.connect(self._replace_last_folder)
        self._show_folder_page(page)

    def _try_last_folder_again(self) -> None:
        last = self._memory.last()
        state = look_at_last_folder(Path(last.path), last.was_in_use)
        if state is FolderState.USABLE:
            self._open_folder(Path(last.path))
        else:
            self._folder_page.show_failed_try(state)

    def _replace_last_folder(self) -> None:
        chosen = ask_for_folder(self, Path(self._memory.last().path))
        if chosen is None:
            return
        page = FolderPage(Purpose.REPLACE_THE_LAST_FOLDER)
        page.choose(chosen)
        page.folder_wanted.connect(self._open_chosen_folder)
        page.left.connect(self._open_last_folder)
        self._show_folder_page(page)

    def _ask_for_another_folder(self, pressed: QPushButton) -> None:
        if not self._may_leave_page():
            return
        self._pressed_button = pressed
        open_folder = Path(self.opts.path)
        page = FolderPage(Purpose.SWITCH, open_folder, self._memory.others_to_switch_to(open_folder))
        page.folder_wanted.connect(self._switch_folder)
        page.left.connect(self._go_back_to_the_open_folder)
        self._show_folder_page(page)

    def _go_back_to_the_open_folder(self) -> None:
        self._close_folder_page()
        self._views.setCurrentWidget(self._view_of_folder)
        if self._pressed_button.isVisible():
            self._pressed_button.setFocus()
        else:
            # A login has ended in the meantime, and leads to another page.
            self.navigation.focus_current()

    def _are_actions_usable(self) -> bool:
        "Their keys would work behind the page that asks for a folder."
        return super()._are_actions_usable() and self._folder_page is None

    def _switch_folder(self, folder: Path) -> None:
        if not self.download_page.is_downloading or confirm(
            self,
            self.tr('Switch the folder?'),
            self.tr('Running downloads are cancelled. The next scan in this folder finds the missing files again.'),
            action=self.tr('Switch folder'),
            icon='folder',
            keep=self.tr('Stay here'),
        ):
            self._open_chosen_folder(folder)

    def _open_chosen_folder(self, folder: Path) -> None:
        try:
            prepare_folder(folder)
        except (OSError, FolderOfTheProgramError) as error:
            logging.error('%s can not be used: %s', folder, error)
            self._folder_page.show_error(error)
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            window = self._place.take(folder, seconds_to_start=SECONDS_TO_ANSWER)
        finally:
            QApplication.restoreOverrideCursor()
        if window is Window.THIS_ONE:
            self._open_folder(folder)
        elif window is Window.ANOTHER_ONE:
            self._folder_page.show_open_elsewhere()
        else:
            tell_that_no_window_answers(self)

    def _open_folder(self, folder: Path) -> None:
        self._memory.remember(folder, is_in_use(folder))
        opts = replace(
            self._opts_without_folder,
            path=str(folder),
            command_line_options=dict(self._opts_without_folder.command_line_options),
        )
        # The next folder can belong to another account.
        self._opts_without_folder.send_token_unencrypted_to = []
        config = ConfigHelper(opts)
        try:
            Session(opts, config).load_config()
        except ConfigHelper.NoConfigError:
            # The window reports a damaged one.
            logging.debug('No settings in %s yet', folder)
        # Without settings, it is the language of the system.
        self._use_language(config.get_language_choice())
        set_log_verbosity(opts)
        log_environment(config.get_valid_yt_dlp_options())
        self._show_folder(opts)
        self._close_folder_page()
        for page in (self.login_page, self.settings_page):
            page.switch_folder_wanted.connect(lambda page=page: self._ask_for_another_folder(page.switch_folder_btn))

    def _use_language(self, language: str) -> None:
        if language != self._language:
            self._language = language
            install_translators(QApplication.instance(), language)

    def _set_logged_in(self, is_logged_in: bool) -> None:
        super()._set_logged_in(is_logged_in)
        if is_logged_in:
            self._memory.remember(Path(self.opts.path), is_in_use=True)

    def _show_folder_page(self, page: QWidget) -> None:
        self._close_folder_page()
        self._folder_page = page
        # Without a window around it, the page only remembers which of its buttons shall have the focus.
        first_button = page.focusWidget()
        self._views.addWidget(page)
        self._views.setCurrentWidget(page)
        first_button.setFocus()
        self._enable_actions()

    def _close_folder_page(self) -> None:
        if self._folder_page is not None:
            self._views.removeWidget(self._folder_page)
            self._folder_page.deleteLater()
            self._folder_page = None
            self._enable_actions()


def tell_that_no_window_answers(parent: QWidget | None) -> None:
    translate = QCoreApplication.translate
    if sys.platform == 'win32':
        monitor = translate('DesktopWindow', 'the task manager')
    elif sys.platform == 'darwin':
        monitor = translate('DesktopWindow', 'the Activity Monitor')
    else:
        monitor = translate('DesktopWindow', 'the system monitor')
    tell(
        parent,
        translate('DesktopWindow', 'Moodle-DL is already open, but does not answer'),
        translate(
            'DesktopWindow',
            'Wait a moment and try again. If that does not help, end Moodle-DL in {} or restart the computer. Your'
            ' files are safe.',
        ).format(monitor),
    )
