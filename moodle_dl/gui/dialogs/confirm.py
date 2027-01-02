from PySide6.QtCore import QEvent, Qt, SignalInstance
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractSlider,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.gui.dialogs import run_dialog
from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.later import call_later
from moodle_dl.gui.theme import ICON_OF_A_STATE, SPACE_LARGE, SPACE_MEDIUM, icon_size
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.forms import button, text_label
from moodle_dl.gui.widgets.page_scroll import PageScroll

_WIDEST_QUESTION = 760
_KEYS_TO_AN_END = {
    Qt.Key.Key_Home: QAbstractSlider.SliderAction.SliderToMinimum,
    Qt.Key.Key_End: QAbstractSlider.SliderAction.SliderToMaximum,
}


def _usable_height(dialog: QDialog) -> int:
    "Without the title bar, whose height is only known when the system has shown it."
    frame = dialog.frameGeometry().height() - dialog.height()
    title_bar = dialog.style().pixelMetric(QStyle.PixelMetric.PM_TitleBarHeight)
    return dialog.screen().availableGeometry().height() - max(frame, title_bar)


class MessageDialog(QDialog):
    """
    A headline, a text, and details that scroll however long they are. On a low screen the whole text scrolls too, so
    that the buttons are always in sight.
    """

    def __init__(self, parent: QWidget, title: str, text: str, details: str, icon: str, color_role: str) -> None:
        super().__init__(parent)
        self.setWindowTitle('Moodle-DL')
        self.setAccessibleName(title)
        self.setAccessibleDescription(text)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE_LARGE)
        page = QWidget()
        columns = QHBoxLayout(page)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(SPACE_LARGE)
        icon_label = QLabel()
        set_label_icon(icon_label, icon, color_role, icon_size(ICON_OF_A_STATE))
        columns.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignTop)
        # A subclass can add controls below the text.
        self.texts = texts = QVBoxLayout()
        texts.setSpacing(SPACE_MEDIUM)
        texts.addWidget(text_label(title, 'headline'))
        texts.addWidget(text_label(text))
        if details:
            self.details = QPlainTextEdit(details)
            self.details.setObjectName('details')
            self.details.setAccessibleName(title)
            self.details.setReadOnly(True)
            self.details.setTabChangesFocus(True)
            self.details.installEventFilter(self)
            texts.addWidget(self.details, 1)
        columns.addLayout(texts, 1)
        self.scroll = PageScroll(page)
        # Without a height of its own, Qt makes a scroll area higher than a short text.
        self.scroll.setMinimumHeight(1)
        layout.addWidget(self.scroll, 1)
        self.buttons = FlowRow()
        layout.addWidget(self.buttons)
        page.installEventFilter(self)
        self.buttons.installEventFilter(self)
        letter = self.fontMetrics().averageCharWidth()
        self._set_width(min(60 * letter, _WIDEST_QUESTION))

    def make_room_for_the_buttons(self) -> None:
        "Three long buttons stand in one line if the dialog does not get too wide."
        needed = self.buttons.width_of_one_line() + 2 * SPACE_LARGE
        self._set_width(max(self.width(), min(needed, _WIDEST_QUESTION)))

    def _set_width(self, width: int) -> None:
        height = self.scroll.widget().sizeHint().height() + self._height_around_the_text()
        self.resize(width, min(height, _usable_height(self)))

    def _height_around_the_text(self) -> int:
        margins = self.layout().contentsMargins()
        return margins.top() + self.layout().spacing() + self.buttons.sizeHint().height() + margins.bottom()

    def _make_room_for_the_text(self) -> None:
        needed = self.scroll.widget().minimumSizeHint().height()
        room = _usable_height(self) - self._height_around_the_text()
        # Without a scroll bar for a moment while the dialog grows, because the text would wrap in other places.
        self.scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded if needed > room else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.scroll.setMinimumHeight(max(0, min(needed, room)))

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.FocusIn:
            # With `until` the whole field, and not only the line with its cursor.
            self.scroll.follow(watched, until=watched)
        elif event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            # The labels only know their height after they have their new width.
            call_later(self, self._make_room_for_the_text)
        return False

    def showEvent(self, event) -> None:
        super().showEvent(event)
        call_later(self, self._make_room_for_the_text)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        "The focus is on a button, which has no use for these keys."
        if event.key() in _KEYS_TO_AN_END:
            self.scroll.verticalScrollBar().triggerAction(_KEYS_TO_AN_END[event.key()])
        elif event.key() in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            # Also at its end, because there is no page around the question that could scroll.
            self.scroll.keyPressEvent(event)
            event.accept()
        else:
            super().keyPressEvent(event)

    def add_button(self, name: str, text: str, kind: str, is_default: bool, on_clicked, icon: str = '') -> QPushButton:
        dialog_button = button(name, text, icon, kind)
        dialog_button.clicked.connect(on_clicked)
        self.buttons.add_at_the_right(dialog_button)
        if is_default:
            dialog_button.setDefault(True)
            dialog_button.setFocus()
        return dialog_button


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
    dialog = MessageDialog(parent, title, text, details, question_icon, color_role)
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
    dialog = MessageDialog(parent, title, text, '', 'info', 'info')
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
    dialog = MessageDialog(parent, title, text, details, 'triangle-alert', 'warning')
    dialog.add_button('keep', keep, '', True, dialog.reject)
    dialog.add_button('do_it', action, 'primary', False, dialog.accept, icon)
    return run_dialog(dialog)


def tell(parent: QWidget, title: str, text: str, details: str = '', is_warning: bool = True) -> None:
    "For what the user has to see before going on. Everything else is a message on the page."
    dialog = MessageDialog(
        parent, title, text, details, *(('triangle-alert', 'warning') if is_warning else ('info', 'info'))
    )
    dialog.add_button('ok', 'OK', 'primary', True, dialog.accept)
    run_dialog(dialog)
