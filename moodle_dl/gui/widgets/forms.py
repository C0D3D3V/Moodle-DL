"""Building blocks of the pages: headings, fields with a label above them, options with an explanation."""

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QPalette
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
    QVBoxLayout,
    QWidget,
)

from moodle_dl.gui.icon_loader import set_icon, set_label_icon
from moodle_dl.gui.theme import SPACE, SPACE_SMALL, icon_size, set_kind
from moodle_dl.gui.widgets.adaptive import TextLabel

# The width of the tick and its gap, so that an explanation starts where the text of its option starts.
OPTION_INDENT = 33


def text_label(text: str, kind: str = '') -> TextLabel:
    "`kind` is title, headline, heading, label, help or empty."
    label = TextLabel(text)
    if kind:
        set_kind(label, kind)
    return label


def button(text: str, icon: str = '', kind: str = '') -> QPushButton:
    "`kind` is primary, danger, flat or empty."
    push_button = QPushButton(text)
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


def field(label: str, widget: QWidget, help_text: str = '', beside: QWidget | None = None) -> QVBoxLayout:
    "The label stands above the field, so that long translations fit."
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


def option(widget: QAbstractButton, explanation: str) -> QVBoxLayout:
    "A check box or radio button with its explanation below it."
    layout = QVBoxLayout()
    layout.setSpacing(0)
    layout.addWidget(widget)
    text = text_label(explanation, 'help')
    text.setContentsMargins(OPTION_INDENT, 0, 0, 0)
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
        self.content.setSpacing(SPACE_SMALL + 2)
        self.content.setContentsMargins(0, 0, 0, SPACE_SMALL)
        if kind:
            set_kind(self, kind)
            icon_role = 'warning'
            self.content.setContentsMargins(SPACE, SPACE, SPACE, SPACE)
        heading = QHBoxLayout()
        heading.setSpacing(SPACE_SMALL + 2)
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

    def __init__(self, icon: str, name: str, explanation: str) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE, SPACE_SMALL, SPACE, SPACE_SMALL)
        self.radio = QRadioButton(name)
        layout.addLayout(option(self.radio, explanation), 1)
        icon_label = QLabel()
        set_label_icon(icon_label, icon, 'accent', 24)
        layout.addWidget(icon_label)
        self.set_chosen(False)

    def set_chosen(self, is_chosen: bool) -> None:
        set_kind(self, 'chosen' if is_chosen else 'choice')

    def mousePressEvent(self, _event) -> None:
        self.radio.setChecked(True)
        self.radio.setFocus()


def scrollable(page: QWidget) -> QScrollArea:
    "Shows the page as it is, and scrolls it only if the window is too small for it."
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    set_kind(page, 'page')
    scroll.setWidget(page)
    return scroll


class PageScroll(QScrollArea):
    "Scrolls a page from top to bottom. `content` is the layout of the page."

    def __init__(self, margins: tuple[int, int, int, int] = (0, 0, SPACE_SMALL, 0)) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMinimumHeight(6 * self.fontMetrics().lineSpacing())
        page = QWidget()
        set_kind(page, 'page')
        self.content = QVBoxLayout(page)
        self.content.setContentsMargins(*margins)
        self.content.setSpacing(SPACE)
        self.setWidget(page)
        self.viewport().setBackgroundRole(QPalette.ColorRole.NoRole)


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
        text_width = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxContents, style_option, self).width()
        style_option.text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, text_width)
        painter.drawControl(QStyle.ControlElement.CE_CheckBox, style_option)


class WheelScrollsThePage(QObject):
    "Without it, a wheel that scrolls the page changes every number field that passes below the mouse."

    def eventFilter(self, widget, event) -> bool:
        if event.type() == QEvent.Type.Wheel and not widget.hasFocus():
            event.ignore()
            return True
        return False
