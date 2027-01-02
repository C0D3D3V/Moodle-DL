"""Building blocks of the pages: headings, fields with a label above them, options with an explanation."""

import html
from collections.abc import Iterable

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QFontMetrics, QKeyEvent, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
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
from moodle_dl.gui.theme import (
    FONT_FACTORS,
    SPACE,
    SPACE_MEDIUM,
    SPACE_SMALL,
    TICK_BORDER,
    TICK_GAP,
    TICK_PADDING,
    current_theme,
    icon_size,
    scaled_font,
    set_kind,
    tick_size,
)
from moodle_dl.gui.widgets.adaptive import FieldLayout, LabelBesideAnIcon, TextLabel, make_room_for_an_info_icon
from moodle_dl.gui.widgets.info import Explanation, InfoButton
from moodle_dl.gui.widgets.page_scroll import bring_into_sight
from moodle_dl.gui.widgets.painting import paint_icon

GAP_BELOW_A_LABEL = 3


def option_indent() -> int:
    "The width of the tick and its gap, so that an explanation starts where the text of its option starts."
    return tick_size() + TICK_BORDER + TICK_PADDING + TICK_GAP


def text_label(text: str, kind: str = '') -> TextLabel:
    "`kind` is title, headline, heading, label, help, muted or empty."
    label = TextLabel(text)
    if kind:
        set_kind(label, kind)
    return label


def button(name: str, text: str, icon: str = '', kind: str = '', is_large: bool = False) -> QPushButton:
    "`name` is the object name, so that tests and agents find the button. `kind` is primary, danger, flat or empty."
    push_button = QPushButton(text)
    push_button.setObjectName(name)
    push_button.setAutoDefault(False)
    if is_large:
        push_button.setProperty('scale', 'large')
    set_button_look(push_button, icon, kind)
    return push_button


def set_button_look(push_button: QPushButton, icon: str, kind: str) -> None:
    if kind or push_button.property('kind'):
        set_kind(push_button, kind)
    if icon:
        set_icon(push_button, icon, {'primary': 'on_accent', 'danger': 'error', 'flat': 'accent'}.get(kind, 'ink'))


def separator() -> QFrame:
    line = QFrame()
    set_kind(line, 'separator')
    return line


class LabelWithInfo(QVBoxLayout):
    "A label with an icon behind it, which opens `more`. `subject` is the object name of what is explained."

    def __init__(self, text: str, kind: str, subject: str, more: str, gap_below_more: int = 0) -> None:
        super().__init__()
        self.setSpacing(SPACE_SMALL)
        self._kind = kind
        explanation = Explanation(more, gap_below_more)
        self.label = LabelBesideAnIcon(text)
        set_kind(self.label, kind)
        row = QHBoxLayout()
        row.setSpacing(SPACE_SMALL)
        row.addWidget(self.label, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(InfoButton(text, subject, explanation), 0, Qt.AlignmentFlag.AlignTop)
        row.addStretch()
        self.addLayout(row)
        self.addWidget(explanation)
        self._fit()
        current_theme().changed.connect(self._fit)

    def _fit(self) -> None:
        make_room_for_an_info_icon(self.label, self._kind)


def field(
    object_name: str,
    label: str,
    widget: QWidget,
    help_text: str = '',
    beside: QWidget | None = None,
    more: str = '',
) -> FieldLayout:
    "The label stands above the field, so that long translations fit. `more` is opened with an icon behind the label."
    widget.setObjectName(object_name)
    layout = FieldLayout()
    layout.setSpacing(GAP_BELOW_A_LABEL)
    widget.setAccessibleName(label)
    if more:
        name = LabelWithInfo(label, 'label', object_name, more, SPACE_SMALL - GAP_BELOW_A_LABEL)
        layout.addLayout(name)
        layout.label = name.label
        layout.has_info_icon = True
    else:
        layout.label = text_label(label, 'label')
        layout.label.setBuddy(widget)
        layout.addWidget(layout.label)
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


def option(widget: QAbstractButton, explanation: str | TextLabel, more: str = '') -> QVBoxLayout:
    """
    @param explanation: A label if its text changes later. Then change the description of the widget too.

    A check box or radio button with one short sentence below it. `more` is opened with an icon behind the name of the
    option, so nothing that has a consequence may stand only there. The option already needs its object name then.
    """
    layout = QVBoxLayout()
    layout.setSpacing(0)
    if more:
        opened_text = Explanation(more)
        row = QHBoxLayout()
        row.setSpacing(SPACE_SMALL)
        row.addWidget(widget)
        row.addWidget(InfoButton(widget.text(), widget.objectName(), opened_text))
        row.addStretch()
        layout.addLayout(row)
    else:
        layout.addWidget(widget)
    text = text_label(explanation, 'help') if isinstance(explanation, str) else explanation
    text.setContentsMargins(option_indent(), 0, 0, 0)
    widget.setAccessibleDescription(text.text())
    layout.addWidget(text)
    if more:
        indented = QHBoxLayout()
        indented.setContentsMargins(option_indent(), SPACE_SMALL, 0, 0)
        indented.addWidget(opened_text)
        layout.addLayout(indented)
    return layout


class Section(QGroupBox):
    """
    A part of a page with a heading. Qt cuts a long title of a group box off, so the title is a label that wraps.
    """

    def __init__(self, title: str, icon: str = '', kind: str = '') -> None:
        super().__init__()
        self._title = title
        self.setAccessibleName(title)
        self._icon = icon
        self._icon_role = 'warning' if kind else 'accent'
        self._icon_label = QLabel()
        self._heading = text_label(title, 'heading')
        self.content = QVBoxLayout(self)
        self.content.setSpacing(SPACE_MEDIUM)
        self.content.setContentsMargins(0, 0, 0, SPACE_SMALL)
        if kind:
            set_kind(self, kind)
            self.content.setContentsMargins(SPACE, SPACE, SPACE, SPACE)
        heading = QHBoxLayout()
        heading.setSpacing(SPACE_MEDIUM)
        if icon:
            heading.addWidget(self._icon_label, 0, Qt.AlignmentFlag.AlignTop)
            self._fit_icon()
            current_theme().changed.connect(self._fit_icon)
        heading.addWidget(self._heading, 1, Qt.AlignmentFlag.AlignTop)
        self.content.addLayout(heading)

    def _fit_icon(self) -> None:
        "Its middle is the middle of the capital letters in the first line, which stand below the middle of the line."
        metrics = QFontMetrics(scaled_font(FONT_FACTORS['heading'], bold=True))
        gap_above_the_icon = round(metrics.ascent() - metrics.capHeight() / 2 - icon_size() / 2)
        set_label_icon(self._icon_label, self._icon, self._icon_role, icon_size())
        self._icon_label.setContentsMargins(0, max(0, gap_above_the_icon), 0, 0)
        self._icon_label.setFixedHeight(icon_size() + max(0, gap_above_the_icon))
        self._heading.setContentsMargins(0, max(0, -gap_above_the_icon), 0, 0)

    def title(self) -> str:
        return self._title


def add_sections(layout: QVBoxLayout, *sections: Section) -> None:
    "With a line between them."
    for number, section in enumerate(sections):
        if number:
            layout.addWidget(separator())
        layout.addWidget(section)


class ChoiceGroup(QButtonGroup):
    "Tab leads to the chosen radio button. Qt itself leads to the first one if the choice was made by the program."

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.buttonToggled.connect(self._lead_tab_to_the_choice)

    def _lead_tab_to_the_choice(self, chosen: QAbstractButton, is_checked: bool) -> None:
        if is_checked:
            for radio in self.buttons():
                radio.setFocusPolicy(Qt.FocusPolicy.StrongFocus if radio is chosen else Qt.FocusPolicy.ClickFocus)


class SearchField(QLineEdit):
    "With a magnifier. An action of QLineEdit would have an icon that does not grow with the font."

    def __init__(self) -> None:
        super().__init__()
        self.setTextMargins(icon_size() + SPACE_SMALL, 0, 0, 0)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        icon_area = QRect(SPACE_MEDIUM + 2, 0, icon_size(), self.height())
        painter = QPainter(self)
        paint_icon(painter, icon_area, self, 'search', 'muted', icon_size())
        painter.end()


def set_answer(checkbox: QCheckBox, is_ticked: bool | None) -> None:
    "@param is_ticked: None if nobody knows it. Then the box is half ticked until the user presses it."
    if is_ticked is None:
        checkbox.setCheckState(Qt.CheckState.PartiallyChecked)
        # Otherwise the third state would come back with every third click.
        checkbox.clicked.connect(lambda: checkbox.setTristate(False))
    else:
        checkbox.setTristate(False)
        checkbox.setCheckState(Qt.CheckState.Checked if is_ticked else Qt.CheckState.Unchecked)


def answer_of(checkbox: QCheckBox) -> bool | None:
    "isChecked() is true for a box that is half ticked."
    return None if checkbox.checkState() == Qt.CheckState.PartiallyChecked else checkbox.isChecked()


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


class ElidedButton(QPushButton):
    "For a name that comes from elsewhere. It is shortened with dots, and the tooltip shows all of it."

    def __init__(self, name: str, text: str, icon: str, kind: str = '', is_large: bool = False) -> None:
        super().__init__()
        self.setObjectName(name)
        self.setAutoDefault(False)
        # It can be narrower than its text.
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        # Qt reads a tooltip as HTML if it looks like that.
        self.setToolTip(f'<span>{html.escape(text)}</span>')
        if is_large:
            self.setProperty('scale', 'large')
        set_button_look(self, icon, kind)
        self.set_text(text)

    def set_text(self, text: str) -> None:
        "Otherwise Qt makes a shortcut of `&`."
        self.setText(text.replace('&', '&&'))

    def _full_text(self) -> str:
        return self.text().replace('&&', '&')

    def minimumSizeHint(self) -> QSize:
        letters = 8 * self.fontMetrics().averageCharWidth()
        whole = super().minimumSizeHint()
        return QSize(min(whole.width(), letters + self._width_beside_the_text()), whole.height())

    def _width_beside_the_text(self) -> int:
        return self.sizeHint().width() - self.fontMetrics().horizontalAdvance(self._full_text())

    def paintEvent(self, _event) -> None:
        painter = QStylePainter(self)
        style_option = QStyleOptionButton()
        self.initStyleOption(style_option)
        if self.width() < self.sizeHint().width():
            room = max(0, self.width() - self._width_beside_the_text())
            shortened = self.fontMetrics().elidedText(self._full_text(), Qt.TextElideMode.ElideRight, room)
            style_option.text = shortened.replace('&', '&&')
        painter.drawControl(QStyle.ControlElement.CE_PushButton, style_option)


_KEYS_WITHOUT_TEXT_THAT_CHANGE_A_VALUE = (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Home, Qt.Key.Key_End)
_KEYS_WITH_TEXT_THAT_CHANGE_NO_VALUE = (
    Qt.Key.Key_Tab,
    Qt.Key.Key_Backtab,
    Qt.Key.Key_Escape,
    Qt.Key.Key_Return,
    Qt.Key.Key_Enter,
)


class _PageScrollsInstead(QObject):
    """
    Without it, a wheel that scrolls the page changes every number field that passes below the mouse, and Page Up and
    Page Down change the value of the field with the focus. The open list of a choice is a window of its own and still
    scrolls.
    """

    def eventFilter(self, widget, event) -> bool:
        is_key = event.type() == QEvent.Type.KeyPress
        is_page_key = is_key and event.key() in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown)
        if event.type() == QEvent.Type.Wheel or is_page_key:
            # Qt passes it on to the page around the field.
            event.ignore()
            return True
        # The page can have scrolled away from the field, and nobody would see the new value.
        return is_key and _can_change_a_value(event) and _scrolls_into_sight(widget)


def _can_change_a_value(event: QKeyEvent) -> bool:
    if event.key() in _KEYS_WITHOUT_TEXT_THAT_CHANGE_A_VALUE:
        return True
    return bool(event.text()) and event.key() not in _KEYS_WITH_TEXT_THAT_CHANGE_NO_VALUE


def _scrolls_into_sight(field: QWidget) -> bool:
    "@return: False if it was in sight already, or if no page can scroll to it"
    before = field.mapTo(field.window(), QPoint(0, 0))
    bring_into_sight(field)
    return field.mapTo(field.window(), QPoint(0, 0)) != before


def let_the_page_scroll_over(fields: Iterable[QWidget]) -> None:
    """
    Every field with a number or a choice needs this: the page scrolls with the wheel and with Page Up and Page Down,
    and these never change the value. The arrow keys, Home and End in a choice, the mouse and typing still do. If the
    field is not in sight, the first key only brings it into sight.
    """
    for number_or_choice in fields:
        # By default the wheel gives such a field the focus.
        number_or_choice.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        number_or_choice.installEventFilter(_PageScrollsInstead(number_or_choice))
