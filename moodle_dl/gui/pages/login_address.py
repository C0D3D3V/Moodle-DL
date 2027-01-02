"The first step of a login: which Moodle."

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QLineEdit

from moodle_dl.core.site_check import SiteCheckError, SiteCheckKind, parse_address
from moodle_dl.gui.pages.login_texts import explain_failed_check
from moodle_dl.gui.pages.text_for_support import copy_text_about_switched_off_apps
from moodle_dl.gui.theme import SPACE_SMALL
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import button, field, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.welcome_frame import WelcomeFrame

_PASSES_BY_ITSELF = (SiteCheckKind.MAINTENANCE, SiteCheckKind.SERVER_PROBLEM)


class AddressStep(WelcomeFrame):
    # With the address, and whether the user accepts http there
    check_wanted = Signal(str, bool)
    cancel_wanted = Signal()
    switch_folder_wanted = Signal()
    back_to_files_wanted = Signal()

    def __init__(self, folder: str, can_switch_folder: bool) -> None:
        super().__init__()
        self._is_checking = False
        self._address_with_accepted_http = ''
        form = self.form.content
        form.addStretch()
        self.headline = text_label('', 'headline')
        form.addWidget(self.headline)
        self.logged_out_message = Message()
        form.addWidget(self.logged_out_message)
        self.switched_off_message = Message()
        self.switched_off_message.setObjectName('switched_off_before_the_login')
        form.addWidget(self.switched_off_message)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText('https://moodle.example.com')
        self.url_input.returnPressed.connect(self._on_continue)
        self.url_input.textChanged.connect(self._forget_result)
        form.addLayout(
            field(
                'moodle_address',
                self.tr('Address of your Moodle'),
                self.url_input,
                self.tr('Open your Moodle in the browser and copy the address from there.'),
                more=self.tr(
                    'Any page of your Moodle will do, for example the page of a course. The program finds the start'
                    ' page by itself. The address often contains the word moodle and the name of your university.'
                ),
            )
        )
        self._add_buttons()
        self._add_result()
        if can_switch_folder:
            self._add_folder(folder)
        self.back_to_files_btn = button('back_to_files', self.tr('Back to my files'), 'arrow-left')
        self.back_to_files_btn.clicked.connect(self.back_to_files_wanted)
        form.addWidget(self.back_to_files_btn, 0, Qt.AlignmentFlag.AlignLeft)
        form.addStretch()
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self._on_escape)
        self.set_login_again(False)

    def _add_buttons(self) -> None:
        self.continue_btn = button('continue', self.tr('Continue'), kind='primary', is_large=True)
        self.continue_btn.clicked.connect(self._on_continue)
        self.cancel_btn = button('cancel_check', self.tr('Cancel'), is_large=True)
        self.cancel_btn.clicked.connect(self._on_cancel)
        self.cancel_btn.hide()
        row = FlowRow()
        row.add(self.continue_btn)
        row.add(self.cancel_btn)
        self.form.content.addWidget(row)

    def _add_result(self) -> None:
        self.message = Message()
        self.form.content.addWidget(self.message)
        self.accept_http_btn = button(
            'continue_without_encryption', self.tr('Continue without encryption'), kind='danger'
        )
        self.accept_http_btn.clicked.connect(self._on_http_accepted)
        self.support_btn = button('copy_text_for_support', self.tr('Copy a text for the support'))
        self.support_btn.clicked.connect(self._copy_text_for_support)
        for control in (self.accept_http_btn, self.support_btn):
            control.hide()
            self.form.content.addWidget(control, 0, Qt.AlignmentFlag.AlignLeft)
        self._support_message = Message()
        self.form.content.addWidget(self._support_message)

    def _add_folder(self, folder: str) -> None:
        self.switch_folder_btn = button('switch_folder', self.tr('Switch folder...'), 'folder', 'flat')
        self.switch_folder_btn.clicked.connect(self.switch_folder_wanted)
        self.form.content.addSpacing(SPACE_SMALL)
        self.form.content.addWidget(text_label(self.tr('Folder: {}').format(folder), 'help'))
        self.form.content.addWidget(self.switch_folder_btn, 0, Qt.AlignmentFlag.AlignLeft)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.focusWidget() is None:
            # Otherwise Qt chooses the icon with the explanation, which stands above the field.
            self.url_input.setFocus()

    # --- What the page shows ---

    def set_login_again(self, is_again: bool) -> None:
        "Then the user can go back to the files."
        self.headline.setText(self.tr('Log in again') if is_again else self.tr('Log in to Moodle'))
        self.back_to_files_btn.setVisible(is_again)

    def show_address(self, address: str) -> None:
        "Ready to be replaced. A permission for http is taken back."
        self._address_with_accepted_http = ''
        self.url_input.setText(address)
        self._forget_result()
        self.form.show_top()
        self.url_input.setFocus()
        self.url_input.selectAll()

    def show_logged_out(self) -> None:
        self._address_with_accepted_http = ''
        self._forget_result()
        self.logged_out_message.show_text(self.tr('You are logged out.'))
        self.url_input.setFocus()

    def show_checking(self, is_checking: bool) -> None:
        self._is_checking = is_checking
        self.url_input.setReadOnly(is_checking)
        self.cancel_btn.setVisible(is_checking)
        if is_checking:
            self.message.show_text(self.tr('Looking for your Moodle...'), 'info')
            self.cancel_btn.setFocus()
        else:
            self.message.clear()
        self.continue_btn.setEnabled(not is_checking)

    def show_failure(self, error: SiteCheckError) -> None:
        self.show_problem(*explain_failed_check(error), is_address_right=error.kind in _PASSES_BY_ITSELF)
        self.accept_http_btn.setVisible(error.kind is SiteCheckKind.ONLY_HTTP)
        self.support_btn.setVisible(error.kind is SiteCheckKind.APPS_OFF)
        answer = next((control for control in (self.accept_http_btn, self.support_btn) if not control.isHidden()), None)
        if answer is not None:
            self.form.follow(self.url_input, until=answer)

    def show_problem(self, text: str, level: str = 'error', is_address_right: bool = False) -> None:
        focused = self.continue_btn if is_address_right else self.url_input
        self.message.show_text(text, level)
        focused.setFocus()
        if not is_address_right:
            self.url_input.selectAll()
        self.form.follow(focused, until=self.message)

    def _forget_result(self) -> None:
        self.message.clear()
        self._support_message.clear()
        self.accept_http_btn.hide()
        self.support_btn.hide()

    # --- What the user does ---

    def _on_continue(self) -> None:
        # Enter in the field does not look at the disabled button.
        if self._is_checking:
            return
        self._forget_result()
        self.logged_out_message.clear()
        address = self.url_input.text()
        if not address.strip():
            self.show_problem(self.tr('Enter the address of your Moodle.'))
            return
        try:
            parse_address(address)
        except SiteCheckError as error:
            self.show_failure(error)
            return
        self.check_wanted.emit(address, self._address_with_accepted_http == address)

    def _on_http_accepted(self) -> None:
        self._address_with_accepted_http = self.url_input.text()
        self._on_continue()

    def _on_cancel(self) -> None:
        self.show_checking(False)
        self.url_input.setFocus()
        self.cancel_wanted.emit()

    def _on_escape(self) -> None:
        if self._is_checking:
            self._on_cancel()
        elif not self.back_to_files_btn.isHidden():
            self.back_to_files_wanted.emit()

    def _copy_text_for_support(self) -> None:
        self._support_message.show_text(copy_text_about_switched_off_apps(self.url_input.text()), 'info')
        self.form.follow_message(self._support_message)
