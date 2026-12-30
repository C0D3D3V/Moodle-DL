from PySide6.QtWidgets import QHBoxLayout, QLabel

from moodle_dl.gui.icon_loader import set_label_icon
from moodle_dl.gui.theme import ICON_IN_A_CARD, SPACE, SPACE_MEDIUM, SPACE_SMALL, icon_size, set_kind
from moodle_dl.gui.widgets.forms import text_label
from moodle_dl.gui.widgets.text_with_buttons import TextWithButtons


class MoodleCard(TextWithButtons):
    "Which Moodle gets the password: its name and its host."

    def __init__(self, name: str, host: str, is_encrypted: bool = True) -> None:
        "`name` is the host too if the Moodle has none."
        super().__init__(ICON_IN_A_CARD, (SPACE, SPACE_MEDIUM, SPACE, SPACE_MEDIUM))
        self.setObjectName('moodle_card')
        set_kind(self, 'card')
        self.set_icon('graduation-cap', 'accent')
        self.texts.addWidget(text_label(name, 'heading'))
        lines = [name] if name == host else [name, host]
        if not is_encrypted:
            lines[1:] = [self.tr('{}, not encrypted').format(host)]
        if len(lines) > 1:
            row = QHBoxLayout()
            row.setSpacing(SPACE_SMALL)
            if not is_encrypted:
                icon = QLabel()
                set_label_icon(icon, 'triangle-alert', 'warning', icon_size())
                row.addWidget(icon)
            row.addWidget(text_label(lines[1], 'muted'), 1)
            self.texts.addLayout(row)
        self.setAccessibleName(', '.join(lines))
