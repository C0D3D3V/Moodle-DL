from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFrame, QLabel, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from moodle_dl.gui.icon_loader import button_icon_size, set_icon
from moodle_dl.gui.theme import SPACE, SPACE_MEDIUM, SPACE_SMALL, set_kind

_LETTERS_OF_A_WIDE_NAVIGATION = 30
_SHARE_OF_THE_WINDOW = 0.2


class SideNavigation(QScrollArea):
    """
    The entries at the left of the window. Each one shows an action, which holds its name and whether it is enabled.

    The entry of the current page is no checked button: a screen reader would call it a check box.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName('side_navigation_scroll')
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._entries: dict[QAction, QToolButton] = {}
        self._icons: dict[QAction, str] = {}
        self._descriptions: dict[QAction, str] = {}
        self._headings: list[QLabel] = []
        self._roomy_width = 0
        self._list = QWidget()
        self._list.setObjectName('side_navigation')
        self._list.setAccessibleName(self.tr('Navigation'))
        self._layout = QVBoxLayout(self._list)
        self._layout.setContentsMargins(SPACE_MEDIUM, SPACE, SPACE_MEDIUM, SPACE)
        self._layout.setSpacing(4)
        self.setWidget(self._list)
        self._fit_width()

    def add_entry(self, action: QAction, icon: str, description: str = '') -> None:
        """
        The entry has the object name of its action, with `go_to_` before it.
        @param description: For screen readers
        """
        entry = QToolButton()
        entry.setObjectName(f'go_to_{action.objectName()}')
        set_icon(action, icon)
        entry.setDefaultAction(action)
        entry.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        entry.setIconSize(button_icon_size())
        entry.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        entry.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._layout.addWidget(entry)
        self._entries[action] = entry
        self._icons[action] = icon
        self._descriptions[action] = description
        self._fit_width()

    def add_heading(self, text: str) -> None:
        heading = QLabel(text)
        self._layout.addWidget(heading)
        self._headings.append(heading)

    def add_stretch(self) -> None:
        self._layout.addStretch()

    def show_current(self, current: QAction | None) -> None:
        for action, entry in self._entries.items():
            is_current = action is current
            set_icon(action, self._icons[action], 'on_accent' if is_current else 'ink')
            set_kind(entry, 'current' if is_current else '')
            entry.setAccessibleDescription(self.tr('This page is open') if is_current else self._descriptions[action])

    def show_entry(self, action: QAction, is_shown: bool) -> None:
        entry = self._entries[action]
        had_focus = entry.hasFocus()
        entry.setVisible(is_shown)
        if had_focus and not is_shown:
            self.focus_current()
        self._fit_width()

    def focus_current(self) -> None:
        for entry in self._entries.values():
            if entry.property('kind') == 'current':
                entry.setFocus()

    def show_names(self, are_shown: bool, width_of_the_window: int) -> None:
        "Without the names, the pages get more room. Tooltips and screen readers still have them."
        letters_width = _LETTERS_OF_A_WIDE_NAVIGATION * self.fontMetrics().averageCharWidth()
        roomy_width = min(letters_width, round(_SHARE_OF_THE_WINDOW * width_of_the_window))
        self._roomy_width = roomy_width if are_shown else 0
        style = Qt.ToolButtonStyle.ToolButtonTextBesideIcon if are_shown else Qt.ToolButtonStyle.ToolButtonIconOnly
        for entry in self._entries.values():
            entry.setToolButtonStyle(style)
        for heading in self._headings:
            heading.setVisible(are_shown)
        self._fit_width()

    def _fit_width(self) -> None:
        "The longest name decides, also with a large font or in another language. A wide window has room for more."
        scroll_bar = self.verticalScrollBar().sizeHint().width() if self.verticalScrollBar().isVisible() else 0
        needed = self._list.sizeHint().width() + scroll_bar + SPACE_SMALL
        self.setFixedWidth(max(needed, self._roomy_width))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_width()
