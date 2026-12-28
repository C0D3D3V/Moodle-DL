"""The list of channels on the Notifications page: the icon and the name of each one, and whether it is on."""

from dataclasses import dataclass

from PySide6.QtCore import QModelIndex, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate

from moodle_dl.gui.theme import SPACE_MEDIUM, SPACE_SMALL, current_theme, icon_size, scaled_font
from moodle_dl.gui.widgets.painting import paint_icon, paint_icon_and_text, paint_text

_ENTRY_ROLE = Qt.ItemDataRole.UserRole + 1
_MARGIN = 10
_GAP_BEFORE_THE_STATE = 12
_LETTERS_OF_A_WIDE_LIST = 31
_SHARE_OF_THE_PAGE = 0.28


@dataclass(frozen=True)
class ChannelEntry:
    name: str
    icon: str
    # None for an entry that can not be turned on.
    is_on: bool | None = None


class ChannelList(QListWidget):
    def __init__(self) -> None:
        super().__init__()
        self._room = 0
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setItemDelegate(_EntryDelegate(self))
        current_theme().changed.connect(self._fit_width)

    def set_entries(self, entries: list[ChannelEntry]) -> None:
        while self.count() < len(entries):
            self.addItem(QListWidgetItem())
        for row, entry in enumerate(entries):
            item = self.item(row)
            item.setText(entry.name)
            item.setData(_ENTRY_ROLE, entry)
            state = self.state_text(entry)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f'{entry.name}, {state}' if state else entry.name)
        self._fit_width()

    def state_text(self, entry: ChannelEntry) -> str:
        on, off = self.possible_states()
        return {True: on, False: off, None: ''}[entry.is_on]

    def possible_states(self) -> tuple[str, str]:
        return self.tr('On'), self.tr('Off')

    def fit_into(self, width_of_the_page: int) -> None:
        self._room = width_of_the_page
        self._fit_width()

    def _fit_width(self) -> None:
        "In a wide page the list is wider than it needs, otherwise the longest entry decides."
        roomy = min(_LETTERS_OF_A_WIDE_LIST * self.fontMetrics().averageCharWidth(), self._room * _SHARE_OF_THE_PAGE)
        scroll_bar = self.verticalScrollBar().sizeHint().width() if self.verticalScrollBar().isVisible() else 0
        self.setFixedWidth(max(self.sizeHintForColumn(0), round(roomy)) + 2 * self.frameWidth() + scroll_bar)


class _EntryDelegate(QStyledItemDelegate):
    def sizeHint(self, _option, index: QModelIndex) -> QSize:
        view: ChannelList = self.parent()
        entry: ChannelEntry = index.data(_ENTRY_ROLE)
        name, state = QFontMetrics(scaled_font(1, bold=True)), QFontMetrics(scaled_font(0.93, bold=True))
        width = 2 * _MARGIN + icon_size() + SPACE_MEDIUM + name.horizontalAdvance(entry.name) + 2
        if entry.is_on is not None:
            width += _GAP_BEFORE_THE_STATE + max(state.horizontalAdvance(text) for text in view.possible_states())
            width += icon_size() + SPACE_SMALL + 2
        return QSize(width, max(44, view.fontMetrics().height() + 22))

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        view: ChannelList = self.parent()
        entry: ChannelEntry = index.data(_ENTRY_ROLE)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if option.state & QStyle.StateFlag.State_Selected:
            self._paint_selection(painter, option.rect, view.hasFocus())
        rect = option.rect.adjusted(_MARGIN, 0, -_MARGIN, 0)
        paint_icon(painter, rect, view, entry.icon, 'ink', icon_size())
        state_left = rect.right() + 1
        state = view.state_text(entry)
        if state:
            state_font = scaled_font(0.93, bold=True)
            state_left -= QFontMetrics(state_font).horizontalAdvance(state) + icon_size() + SPACE_SMALL + 1
            icon, color_role = ('circle-check', 'success') if entry.is_on else ('minus', 'muted')
            state_rect = QRect(state_left, rect.y(), rect.right() + 1 - state_left, rect.height())
            paint_icon_and_text(painter, state_rect, view, icon, state, state_font, color_role)
            state_left -= _GAP_BEFORE_THE_STATE
        name_rect = QRect(rect)
        name_rect.setLeft(rect.x() + icon_size() + SPACE_MEDIUM)
        name_rect.setRight(state_left)
        paint_text(painter, name_rect, entry.name, scaled_font(1, bold=True), 'ink')
        painter.restore()

    @staticmethod
    def _paint_selection(painter: QPainter, rect: QRect, has_focus: bool) -> None:
        colors = current_theme().colors
        line = 3 if has_focus else 1
        painter.setPen(QPen(QColor(colors.focus if has_focus else colors.accent), line))
        painter.setBrush(QColor(colors.soft))
        inset = line / 2
        painter.drawRoundedRect(QRectF(rect).adjusted(inset, inset, -inset, -inset), 6, 6)
