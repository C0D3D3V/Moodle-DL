from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFrame, QLabel, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from moodle_dl.gui.icon_loader import button_icon_size
from moodle_dl.gui.theme import SPACE


class SideNavigation(QScrollArea):
    "The entries at the left of the window. Each one shows an action, which holds its name, icon and state."

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName('side_navigation_scroll')
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._entries: list[QToolButton] = []
        self._headings: list[QLabel] = []
        self._list = QWidget()
        self._list.setObjectName('side_navigation')
        self._layout = QVBoxLayout(self._list)
        self._layout.setContentsMargins(SPACE // 2, SPACE, SPACE // 2, SPACE)
        self._layout.setSpacing(2)
        self.setWidget(self._list)
        self._fit_width()

    def add_entry(self, action: QAction) -> None:
        entry = QToolButton()
        entry.setDefaultAction(action)
        entry.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        entry.setIconSize(button_icon_size())
        entry.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        entry.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._layout.addWidget(entry)
        self._entries.append(entry)
        self._fit_width()

    def add_heading(self, text: str) -> None:
        heading = QLabel(text)
        self._layout.addWidget(heading)
        self._headings.append(heading)

    def add_stretch(self) -> None:
        self._layout.addStretch()

    def show_names(self, are_shown: bool) -> None:
        "Without the names, the pages get more room. Tooltips and screen readers still have them."
        style = Qt.ToolButtonStyle.ToolButtonTextBesideIcon if are_shown else Qt.ToolButtonStyle.ToolButtonIconOnly
        for entry in self._entries:
            entry.setToolButtonStyle(style)
        for heading in self._headings:
            heading.setVisible(are_shown)
        self._fit_width()

    def _fit_width(self) -> None:
        "The longest name decides, also with a large font or in another language."
        scroll_bar = self.verticalScrollBar().sizeHint().width() if self.verticalScrollBar().isVisible() else 0
        self.setFixedWidth(self._list.sizeHint().width() + scroll_bar + SPACE // 2)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_width()
