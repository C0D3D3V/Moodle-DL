from PySide6.QtCore import Qt, SignalInstance
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from moodle_dl.gui.dialogs import run_dialog
from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.theme import ICON_OF_A_STATE, SPACE_LARGE, SPACE_MEDIUM, icon_size
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import button, text_label

_WIDEST_QUESTION = 760


class _MessageDialog(QDialog):
    "A headline, a text, and details that scroll however long they are."

    def __init__(self, parent: QWidget, title: str, text: str, details: str, icon: str, color_role: str) -> None:
        super().__init__(parent)
        self.setWindowTitle('Moodle-DL')
        self.setAccessibleName(title)
        self.setAccessibleDescription(text)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE_LARGE)
        columns = QHBoxLayout()
        columns.setSpacing(SPACE_LARGE)
        icon_label = QLabel()
        set_label_icon(icon_label, icon, color_role, icon_size(ICON_OF_A_STATE))
        columns.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(SPACE_MEDIUM)
        texts.addWidget(text_label(title, 'headline'))
        texts.addWidget(text_label(text))
        if details:
            self.details = QPlainTextEdit(details)
            self.details.setObjectName('details')
            self.details.setAccessibleName(title)
            self.details.setReadOnly(True)
            self.details.setTabChangesFocus(True)
            texts.addWidget(self.details, 1)
        columns.addLayout(texts, 1)
        layout.addLayout(columns, 1)
        self.buttons = FlowRow()
        layout.addWidget(self.buttons)
        letter = self.fontMetrics().averageCharWidth()
        self.resize(min(60 * letter, _WIDEST_QUESTION), self.sizeHint().height())

    def make_room_for_the_buttons(self) -> None:
        "Three long buttons stand in one line if the dialog does not get too wide."
        needed = self.buttons.width_of_one_line() + 2 * SPACE_LARGE
        self.resize(max(self.width(), min(needed, _WIDEST_QUESTION)), self.sizeHint().height())

    def add_button(self, name: str, text: str, kind: str, is_default: bool, on_clicked, icon: str = '') -> None:
        dialog_button = button(name, text, icon, kind)
        dialog_button.clicked.connect(on_clicked)
        self.buttons.add_at_the_right(dialog_button)
        if is_default:
            dialog_button.setDefault(True)
            dialog_button.setFocus()


def confirm(
    parent: QWidget,
    title: str,
    text: str,
    action: str,
    keep: str,
    icon: str = '',
    is_dangerous: bool = False,
    withdrawn_by: SignalInstance | None = None,
    details: str = '',
) -> bool:
    """
    The buttons say what they do. `keep` changes nothing and is the default, also for Escape.

    `icon` is the one of the action. A dangerous action has it only on its button, because the question warns.
    `withdrawn_by` closes the question like Escape. `details` scroll below the text.
    """
    question_icon, color_role = ('triangle-alert', 'warning') if is_dangerous else (icon or 'info', 'info')
    dialog = _MessageDialog(parent, title, text, details, question_icon, color_role)
    dialog.add_button('keep', keep, '', True, dialog.reject)
    if withdrawn_by is not None:
        withdrawn_by.connect(dialog.reject)
    dialog.add_button('do_it', action, 'danger' if is_dangerous else 'primary', False, dialog.accept, icon)
    return run_dialog(dialog)


def choose(parent: QWidget, title: str, text: str, keep: str, actions: dict[str, str]) -> str | None:
    """
    @param actions: The texts of the buttons by their names, the last one is the way on.
    @return: The name of the pressed button, None for `keep`, which is the default, also for Escape
    """
    dialog = _MessageDialog(parent, title, text, '', 'info', 'info')
    pressed = []
    dialog.add_button('keep', keep, '', True, dialog.reject)
    for name, action in actions.items():
        kind = 'primary' if name == list(actions)[-1] else ''

        def press(_checked: bool = False, name: str = name) -> None:
            pressed.append(name)
            dialog.accept()

        dialog.add_button(name, action, kind, False, press)
    dialog.make_room_for_the_buttons()
    return pressed[0] if run_dialog(dialog) and pressed else None


def offer_to_try_again(parent: QWidget, title: str, text: str, details: str, keep: str, action: str, icon: str) -> bool:
    "After a failure. `keep` is the default, also for Escape."
    dialog = _MessageDialog(parent, title, text, details, 'triangle-alert', 'warning')
    dialog.add_button('keep', keep, '', True, dialog.reject)
    dialog.add_button('do_it', action, 'primary', False, dialog.accept, icon)
    return run_dialog(dialog)


def tell(parent: QWidget, title: str, text: str, details: str = '', is_warning: bool = True) -> None:
    "For what the user has to see before going on. Everything else is a message on the page."
    dialog = _MessageDialog(
        parent, title, text, details, *(('triangle-alert', 'warning') if is_warning else ('info', 'info'))
    )
    dialog.add_button('ok', 'OK', 'primary', True, dialog.accept)
    run_dialog(dialog)
