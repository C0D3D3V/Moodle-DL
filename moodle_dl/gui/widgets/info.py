"""An icon behind the name of an option. It opens a longer explanation in the page, so that nothing is covered."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QToolButton, QVBoxLayout, QWidget

from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.icon_loader import set_icon
from moodle_dl.gui.theme import SPACE, SPACE_MEDIUM, current_theme, info_button_size, set_kind
from moodle_dl.gui.widgets.adaptive import TextLabel
from moodle_dl.gui.widgets.page_scroll import page_scroll_around


class Explanation(QWidget):
    "The text that an `InfoButton` opens. `gap_below` is only there while it is open."

    def __init__(self, text: str, gap_below: int = 0) -> None:
        super().__init__()
        outside = QVBoxLayout(self)
        outside.setContentsMargins(0, 0, 0, gap_below)
        self.frame = QFrame()
        set_kind(self.frame, 'explanation')
        outside.addWidget(self.frame)
        inside = QVBoxLayout(self.frame)
        inside.setContentsMargins(SPACE, SPACE_MEDIUM, SPACE, SPACE_MEDIUM)
        self.label = TextLabel(text)
        inside.addWidget(self.label)
        self.hide()


class InfoButton(QToolButton):
    """
    Opens and closes the explanation. Not checkable, because a screen reader would call it a check box.

    `about` is the name of what is explained, `subject` the object name of its control.
    """

    def __init__(self, about: str, subject: str, explanation: Explanation) -> None:
        super().__init__()
        self._explanation = explanation
        self.setObjectName(f'info_{subject}')
        set_kind(self, 'info')
        set_icon(self, 'info', 'info', is_alone=True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(self.tr('Info: {}').format(about))
        self.setToolTip(self.tr('More about this'))
        self._fit()
        current_theme().changed.connect(self._fit)
        self.clicked.connect(self._toggle)

    def _fit(self) -> None:
        self.setFixedSize(info_button_size(), info_button_size())

    def is_open(self) -> bool:
        return not self._explanation.isHidden()

    def close_explanation(self) -> None:
        self._explanation.hide()
        self.setAccessibleDescription('')

    def _toggle(self) -> None:
        if self.is_open():
            self.close_explanation()
            announce(self, self.tr('Closed'))
            return
        self._explanation.show()
        self.setAccessibleDescription(self._explanation.label.text())
        announce(self, self._explanation.label.text())
        if scroll := page_scroll_around(self):
            scroll.follow(self, until=self._explanation)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
        elif event.key() == Qt.Key.Key_Escape and self.is_open():
            # Accepted, so that it does not close the dialog around it as well.
            self._toggle()
        else:
            super().keyPressEvent(event)


def close_explanations(page: QWidget) -> None:
    "A page that is opened anew shows only its short sentences."
    for info_button in page.findChildren(InfoButton):
        info_button.close_explanation()
