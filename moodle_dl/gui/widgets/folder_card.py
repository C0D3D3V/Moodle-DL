from moodle_dl.gui.theme import ICON_IN_A_CARD, SPACE, SPACE_MEDIUM, set_kind
from moodle_dl.gui.widgets.forms import text_label
from moodle_dl.gui.widgets.text_with_buttons import TextWithButtons


class FolderCard(TextWithButtons):
    "A folder with its whole path, and a sentence about it."

    def __init__(self) -> None:
        super().__init__(ICON_IN_A_CARD, (SPACE, SPACE_MEDIUM, SPACE, SPACE_MEDIUM))
        self.setObjectName('folder_card')
        set_kind(self, 'card')
        self.set_icon('folder', 'accent')
        self.path = text_label('', 'heading')
        self.path.make_selectable()
        self.sentence = text_label('', 'muted')
        self.texts.addWidget(self.path)
        self.texts.addWidget(self.sentence)

    def show_folder(self, path: str, sentence: str) -> None:
        self.path.setText(path)
        self.sentence.setText(sentence)
        self.setAccessibleName(self.tr('Folder: {}. {}').format(path, sentence))

    def text(self) -> str:
        return f'{self.path.text()}. {self.sentence.text()}'
