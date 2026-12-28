"""Building blocks of the pages: headings, fields with a label above them, options with an explanation."""

import shiboken6
from PySide6.QtCore import QElapsedTimer, QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.gui.accessibility import show_full_text
from moodle_dl.gui.icon_loader import set_icon, set_label_icon
from moodle_dl.gui.later import call_later
from moodle_dl.gui.theme import (
    ICON_IN_A_CARD,
    SPACE,
    SPACE_MEDIUM,
    SPACE_SMALL,
    TICK_BORDER,
    TICK_GAP,
    TICK_PADDING,
    icon_size,
    set_kind,
    tick_size,
)
from moodle_dl.gui.widgets.adaptive import TextLabel

_FOLLOW_MILLISECONDS = 1000
_SEEN_AROUND_THE_FOCUS = 64


def option_indent() -> int:
    "The width of the tick and its gap, so that an explanation starts where the text of its option starts."
    return tick_size() + TICK_BORDER + TICK_PADDING + TICK_GAP


def text_label(text: str, kind: str = '') -> TextLabel:
    "`kind` is title, headline, heading, label, help or empty."
    label = TextLabel(text)
    if kind:
        set_kind(label, kind)
    return label


def button(name: str, text: str, icon: str = '', kind: str = '') -> QPushButton:
    "`name` is the object name, so that tests and agents find the button. `kind` is primary, danger, flat or empty."
    push_button = QPushButton(text)
    push_button.setObjectName(name)
    push_button.setAutoDefault(False)
    if kind:
        set_kind(push_button, kind)
    if icon:
        set_icon(push_button, icon, {'primary': 'on_accent', 'danger': 'error', 'flat': 'accent'}.get(kind, 'ink'))
    return push_button


def separator() -> QFrame:
    line = QFrame()
    set_kind(line, 'separator')
    return line


def field(
    object_name: str, label: str, widget: QWidget, help_text: str = '', beside: QWidget | None = None
) -> QVBoxLayout:
    "The label stands above the field, so that long translations fit."
    widget.setObjectName(object_name)
    layout = QVBoxLayout()
    layout.setSpacing(3)
    name = text_label(label, 'label')
    name.setBuddy(widget)
    widget.setAccessibleName(label)
    layout.addWidget(name)
    if help_text:
        layout.addWidget(text_label(help_text, 'help'))
        widget.setAccessibleDescription(help_text)
    if beside is None:
        layout.addWidget(widget)
    else:
        row = QHBoxLayout()
        row.setSpacing(SPACE_SMALL)
        row.addWidget(widget, 1)
        row.addWidget(beside)
        layout.addLayout(row)
    return layout


def lines_field(example: str) -> QTextEdit:
    "For a list with one entry per line."
    lines = QTextEdit()
    lines.setPlaceholderText(example)
    lines.setAcceptRichText(False)
    # Otherwise the keyboard can not leave the field.
    lines.setTabChangesFocus(True)
    # The style sheet sets the height.
    lines.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return lines


def option(widget: QAbstractButton, explanation: str) -> QVBoxLayout:
    "A check box or radio button with its explanation below it."
    layout = QVBoxLayout()
    layout.setSpacing(0)
    layout.addWidget(widget)
    text = text_label(explanation, 'help')
    text.setContentsMargins(option_indent(), 0, 0, 0)
    widget.setAccessibleDescription(explanation)
    layout.addWidget(text)
    return layout


class Section(QGroupBox):
    """
    A part of a page with a heading. Qt cuts a long title of a group box off, so the title is a label that wraps.
    """

    def __init__(self, title: str, icon: str = '', kind: str = '') -> None:
        super().__init__()
        self._title = title
        self.setAccessibleName(title)
        icon_role = 'accent'
        self.content = QVBoxLayout(self)
        self.content.setSpacing(SPACE_MEDIUM)
        self.content.setContentsMargins(0, 0, 0, SPACE_SMALL)
        if kind:
            set_kind(self, kind)
            icon_role = 'warning'
            self.content.setContentsMargins(SPACE, SPACE, SPACE, SPACE)
        heading = QHBoxLayout()
        heading.setSpacing(SPACE_MEDIUM)
        if icon:
            icon_label = QLabel()
            set_label_icon(icon_label, icon, icon_role, icon_size())
            heading.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignTop)
        heading.addWidget(text_label(title, 'heading'), 1)
        self.content.addLayout(heading)

    def title(self) -> str:
        return self._title


class ChoiceGroup(QButtonGroup):
    "Tab leads to the chosen radio button. Qt itself leads to the first one if the choice was made by the program."

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.buttonToggled.connect(self._lead_tab_to_the_choice)

    def _lead_tab_to_the_choice(self, chosen: QAbstractButton, is_checked: bool) -> None:
        if is_checked:
            for radio in self.buttons():
                radio.setFocusPolicy(Qt.FocusPolicy.StrongFocus if radio is chosen else Qt.FocusPolicy.ClickFocus)


class ChoiceCard(QFrame):
    "One of several ways, with a sentence that helps to choose. A click anywhere on the card chooses it."

    def __init__(self, icon: str, name: str, explanation: str, question: str) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE, SPACE_SMALL, SPACE, SPACE_SMALL)
        self.radio = QRadioButton(name)
        layout.addLayout(option(self.radio, explanation), 1)
        self.radio.setAccessibleDescription(f'{question} {explanation}')
        icon_label = QLabel()
        set_label_icon(icon_label, icon, 'accent', icon_size(ICON_IN_A_CARD))
        layout.addWidget(icon_label)
        self.set_chosen(False)

    def set_chosen(self, is_chosen: bool) -> None:
        set_kind(self, 'chosen' if is_chosen else 'choice')

    def mousePressEvent(self, _event) -> None:
        self.radio.setChecked(True)
        self.radio.setFocus()


class PageScroll(QScrollArea):
    """
    Scrolls a page from top to bottom. `content` is the layout of a new page, unless `page` is given.

    A field that just got the focus stays in sight while the page around it still changes, for example because a
    message appears.
    """

    def __init__(
        self, page: QWidget | None = None, margins: tuple[int, int, int, int] = (0, 0, SPACE_SMALL, 0)
    ) -> None:
        super().__init__()
        self._followed: QWidget | None = None
        self._followed_until: QWidget | None = None
        self._followed_since = QElapsedTimer()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if page is None:
            page = QWidget()
            self.content = QVBoxLayout(page)
            self.content.setContentsMargins(*margins)
            self.content.setSpacing(SPACE)
            self.setMinimumHeight(6 * self.fontMetrics().lineSpacing())
        set_kind(page, 'page')
        self.setWidget(page)
        page.installEventFilter(self)

    def follow(self, focused: QWidget, until: QWidget | None = None) -> None:
        "`until` is a widget below that should be in sight too, for example a message."
        if focused is not self._followed or until is not None:
            self._followed_until = until
        self._followed = focused
        self._followed_since.start()
        self._show_followed()

    def show_top(self) -> None:
        self._followed = None
        self.verticalScrollBar().setValue(0)

    def _show_followed(self) -> None:
        if self._followed is None or not shiboken6.isValid(self._followed):
            return
        if self._followed_since.elapsed() < _FOLLOW_MILLISECONDS and self._followed is self.window().focusWidget():
            until = self._followed_until
            if until is not None and shiboken6.isValid(until):
                self.ensureWidgetVisible(until, 0, 0)
                self.ensureWidgetVisible(self._followed, 0, 0)
            else:
                # The control after it is in sight too, for example the button below the last field.
                self.ensureWidgetVisible(self._followed, 0, _SEEN_AROUND_THE_FOCUS)

    def eventFilter(self, page, event) -> bool:
        if page is self.widget() and event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            call_later(self, self._show_followed)
        return False

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        call_later(self, self._show_followed)


class ElidedCheckBox(QCheckBox):
    "Shortens a long text with dots in place of making the page wider. The tooltip shows all of it."

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setToolTip(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def paintEvent(self, _event) -> None:
        painter = QStylePainter(self)
        style_option = QStyleOptionButton()
        self.initStyleOption(style_option)
        style_option.text = self._shortened_text(style_option)
        painter.drawControl(QStyle.ControlElement.CE_CheckBox, style_option)

    def _shortened_text(self, style_option: QStyleOptionButton) -> str:
        text_width = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxContents, style_option, self).width()
        return self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, text_width)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        style_option = QStyleOptionButton()
        self.initStyleOption(style_option)
        if event.reason() != Qt.FocusReason.MouseFocusReason and self._shortened_text(style_option) != self.text():
            show_full_text(self, self.rect(), self.text())


class WheelScrollsThePage(QObject):
    "Without it, a wheel that scrolls the page changes every number field that passes below the mouse."

    def eventFilter(self, widget, event) -> bool:
        if event.type() == QEvent.Type.Wheel and not widget.hasFocus():
            event.ignore()
            return True
        return False
