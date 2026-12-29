from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.theme import (
    ICON_IN_A_CARD,
    SPACE,
    SPACE_BESIDE_A_PAGE,
    SPACE_BESIDE_THE_LOGIN,
    SPACE_LARGE,
    icon_size,
)
from moodle_dl.gui.widgets.forms import text_label
from moodle_dl.gui.widgets.page_scroll import PageScroll

_LETTERS_WITH_WELCOME = 90
_LETTERS_WITH_MUCH_ROOM = 125


class WelcomeFrame(QWidget):
    "The frame of the pages before the login: the welcome at the left, and `form` at the right."

    def __init__(self) -> None:
        super().__init__()
        columns = QHBoxLayout(self)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(0)
        self._welcome = self._build_welcome()
        columns.addWidget(self._welcome, 1)
        self.form = PageScroll()
        columns.addWidget(self.form, 2)

    def _build_welcome(self) -> QFrame:
        welcome = QFrame()
        welcome.setObjectName('welcome')
        layout = QVBoxLayout(welcome)
        layout.setContentsMargins(SPACE_BESIDE_A_PAGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE_LARGE)
        layout.addStretch()
        layout.addWidget(text_label(self.tr('Your course files,\non your computer'), 'welcome title'))
        layout.addSpacing(SPACE)
        for icon, step, explanation in (
            ('log-in', self.tr('Log in once'), self.tr('Your password is not saved.')),
            ('list-checks', self.tr('Choose your courses'), self.tr('And what to download from them.')),
            ('download', self.tr('Download'), self.tr('Later only what is new or changed.')),
        ):
            row = QHBoxLayout()
            row.setSpacing(SPACE)
            icon_label = QLabel()
            set_label_icon(icon_label, icon, 'on_welcome', icon_size(ICON_IN_A_CARD))
            row.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignTop)
            texts = QVBoxLayout()
            texts.setSpacing(0)
            texts.addWidget(text_label(step, 'heading'))
            texts.addWidget(text_label(explanation))
            row.addLayout(texts, 1)
            layout.addLayout(row)
        layout.addStretch()
        return welcome

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # The form needs the width more than the welcome does, also with a large font.
        letters = self.width() // self.fontMetrics().averageCharWidth()
        self._welcome.setVisible(letters > _LETTERS_WITH_WELCOME)
        beside = SPACE_BESIDE_THE_LOGIN if letters > _LETTERS_WITH_MUCH_ROOM else SPACE_BESIDE_A_PAGE
        self.form.content.setContentsMargins(beside, SPACE_LARGE, beside, SPACE_LARGE)
