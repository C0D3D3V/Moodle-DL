"""The pages that ask for the folder of Moodle-DL. What a folder means is decided in core/folder_choice.py."""

from collections.abc import Sequence
from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QSize, QStandardPaths, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QFileDialog,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.core.folder_choice import (
    FolderChoice,
    FolderKind,
    FolderOfTheProgramError,
    FolderState,
    choose_folder,
    find_cloud,
    is_disk_full,
    is_same_folder,
    propose_folder,
)
from moodle_dl.error_text import describe_error
from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.icon_loader import set_icon
from moodle_dl.gui.later import call_later
from moodle_dl.gui.theme import SPACE_SMALL
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.folder_card import FolderCard
from moodle_dl.gui.widgets.forms import button, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.welcome_frame import WelcomeFrame

_MIN_LETTERS_OF_A_PATH = 20


class Purpose(Enum):
    FIRST_START = auto()
    # The last folder is gone, and the student looks for it or begins anew.
    REPLACE_THE_LAST_FOLDER = auto()
    SWITCH = auto()


def _home() -> Path:
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.HomeLocation))


def _shared_folders() -> list[Path]:
    places = QStandardPaths.StandardLocation
    names = (QStandardPaths.writableLocation(place) for place in (places.DocumentsLocation, places.DesktopLocation))
    return [_home(), *(Path(name) for name in names if name)]


def ask_for_folder(parent: QWidget, start: Path) -> Path | None:
    "Opens the window of the system. @return: None if the student cancels"
    while not start.is_dir() and start != start.parent:
        start = start.parent
    title = QCoreApplication.translate('FolderPage', 'Choose the folder for Moodle-DL')
    chosen = QFileDialog.getExistingDirectory(parent, title, str(start))
    return Path(chosen) if chosen else None


class _PageAboutAFolder(WelcomeFrame):
    "Reads itself out loud when it opens."

    def __init__(self) -> None:
        super().__init__()
        self.card = FolderCard()
        self.message = Message()
        self.headline = text_label('', 'headline')
        self.text = text_label('')

    def showEvent(self, event) -> None:
        super().showEvent(event)
        call_later(self, lambda: announce(self, self._spoken_text()))

    def _spoken_text(self) -> str:
        return ' '.join((f'{self.headline.text()}.', self.text.text(), self.card.text(), self.message.text()))

    def _show_message(self, text: str, level: str, focused: QWidget, is_announced: bool = True) -> None:
        self.message.show_text(text, level, is_announced)
        focused.setFocus()
        self.form.follow(focused, until=self.message)


class FolderPage(_PageAboutAFolder):
    # With the path. Nothing is created before.
    folder_wanted = Signal(object)
    left = Signal()

    def __init__(self, purpose: Purpose, open_folder: Path | None = None, used_folders: Sequence[Path] = ()) -> None:
        """
        @param open_folder: The folder that the window shows now. Only for SWITCH, like `used_folders`. The page for
            REPLACE_THE_LAST_FOLDER is complete after choose().
        """
        super().__init__()
        self._purpose = purpose
        self._open_folder = open_folder
        self._path = open_folder
        layout = self.form.content
        layout.addStretch()
        if purpose is Purpose.SWITCH:
            layout.addWidget(self._make_back_button('arrow-left', ''), 0, Qt.AlignmentFlag.AlignLeft)
            self.headline.setText(self.tr('Which folder should Moodle-DL open?'))
            self.text.setText(self.tr('The files in the folder of now stay where they are.'))
        else:
            self.headline.setText(self.tr('Where should your course files go?'))
            self.text.setText(
                self.tr(
                    'Moodle-DL saves everything in one folder: your files, your settings and your login. So do not'
                    ' share this folder with anyone.'
                )
            )
        layout.addWidget(self.headline)
        layout.addWidget(self.text)
        self.other_btn = button('other_folder', self.tr('Other folder...'))
        self.other_btn.clicked.connect(self._on_other_folder)
        self.card.add_button(self.other_btn)
        layout.addWidget(self.card)
        self.used_folder_btns = [self._used_folder_button(path) for path in used_folders]
        if self.used_folder_btns:
            layout.addWidget(text_label(self.tr('Folders you have used'), 'label'))
            used = QVBoxLayout()
            used.setSpacing(SPACE_SMALL)
            for used_folder_btn in self.used_folder_btns:
                used.addWidget(used_folder_btn, 0, Qt.AlignmentFlag.AlignLeft)
            layout.addLayout(used)
        layout.addWidget(self.message)
        if purpose is not Purpose.SWITCH:
            layout.addWidget(
                text_label(
                    self.tr('Have you used Moodle-DL before? Then choose your folder from then.'),
                    'help',
                )
            )
        self.continue_btn = button('continue', '', kind='primary', is_large=True)
        self.continue_btn.clicked.connect(lambda: self.folder_wanted.emit(self._path))
        buttons = FlowRow()
        buttons.add(self.continue_btn)
        if purpose is Purpose.REPLACE_THE_LAST_FOLDER:
            buttons.add(self._make_back_button('', 'flat'))
        layout.addWidget(buttons)
        layout.addStretch()

        if purpose is Purpose.SWITCH:
            self._show_open_folder()
            (*self.used_folder_btns, self.other_btn)[0].setFocus()
        elif purpose is Purpose.FIRST_START:
            self.show_choice(propose_folder(_home()))

    def _make_back_button(self, icon: str, kind: str) -> QPushButton:
        self.back_btn = button('back', self.tr('Back'), icon, kind)
        self.back_btn.setShortcut(QKeySequence(Qt.Key.Key_Escape))
        self.back_btn.clicked.connect(self.left)
        return self.back_btn

    def _used_folder_button(self, path: Path) -> QPushButton:
        used_folder_btn = _PathButton(str(path))
        used_folder_btn.clicked.connect(lambda: self.choose(path))
        return used_folder_btn

    def _on_other_folder(self) -> None:
        chosen = ask_for_folder(self, self._path)
        if chosen is not None:
            self.choose(chosen)

    def choose(self, folder: Path) -> None:
        self.show_choice(choose_folder(folder, _shared_folders()))

    def show_choice(self, choice: FolderChoice) -> None:
        self._path = choice.path
        if self._open_folder is not None and is_same_folder(choice.path, self._open_folder):
            self._show_open_folder()
            self.other_btn.setFocus()
            announce(self, self.card.text())
            return
        self.card.show_folder(str(choice.path), self._sentence_about(choice))
        is_new_beginning = self._purpose is Purpose.REPLACE_THE_LAST_FOLDER and not choice.is_in_use
        if self._purpose is Purpose.SWITCH:
            self.continue_btn.setText(self.tr('Open'))
        else:
            self.continue_btn.setText(self.tr('Begin anew') if is_new_beginning else self.tr('Continue'))
        self.continue_btn.setEnabled(True)
        self.continue_btn.setAccessibleDescription(self.card.text())
        warnings = [self._warning_about_a_new_beginning()] if is_new_beginning else []
        cloud = find_cloud(choice.path)
        if cloud is not None:
            warnings.append(self._warning_about_a_cloud(cloud))
        self.message.clear()
        if warnings:
            self._show_message('\n\n'.join(warnings), 'warning', self.continue_btn, is_announced=False)
        self.continue_btn.setFocus()
        # Together with the folder, because it belongs to it.
        if self.isVisible():
            announce(self, f'{self.card.text()} {self.message.text()}')

    def _show_open_folder(self) -> None:
        self._path = self._open_folder
        self.message.clear()
        self.card.show_folder(str(self._open_folder), self.tr('This folder is open now.'))
        self.continue_btn.setText(self.tr('Open'))
        self.continue_btn.setEnabled(False)

    def _sentence_about(self, choice: FolderChoice) -> str:
        if choice.old_place is not None:
            return self.tr('Files of Moodle-DL from {} are here. It goes on with them.').format(choice.old_place)
        return {
            FolderKind.NEW: self.tr('This folder will be created.'),
            FolderKind.EMPTY: self.tr('This folder is empty.'),
            FolderKind.IN_USE: self.tr('Files of Moodle-DL are already here. It goes on with them.'),
            FolderKind.IN_USE_AROUND_THE_CHOSEN: self.tr(
                'This is the folder of Moodle-DL around "{}". It goes on with it.'
            ),
            FolderKind.NEW_INSIDE_THE_CHOSEN: self.tr(
                'This folder will be created, because there are already other files in "{}".'
            ),
        }[choice.kind].format(choice.name_of_the_chosen)

    def _warning_about_a_new_beginning(self) -> str:
        return self.tr(
            'There is nothing of Moodle-DL in this folder. It would begin anew here: log in again and download'
            ' everything again.'
        )

    def _warning_about_a_cloud(self, cloud: str) -> str:
        return self.tr(
            'This folder seems to be synced with {}. Then your login lies in the cloud too, and the syncing can'
            ' disturb Moodle-DL. A folder that is only on this computer is better.'
        ).format(cloud or self.tr('a cloud'))

    def show_error(self, error: OSError | FolderOfTheProgramError) -> None:
        "The folder can not be used."
        if isinstance(error, FolderOfTheProgramError):
            text = self.tr(
                'This folder belongs to the program and is deleted when you update or remove it. Choose another one.'
            )
        elif is_disk_full(error):
            text = self.tr('There is no space left on this drive. Free up space, or choose another folder.')
        else:
            text = self.tr('Moodle-DL may not save anything in this folder. Choose another one.')
            text = f'{text}\n{describe_error(error)}'
        self._show_message(text, 'error', self.other_btn)

    def show_open_elsewhere(self) -> None:
        self._show_message(self.tr('This folder is already open in another window.'), 'info', self.other_btn)


class LostFolderPage(_PageAboutAFolder):
    "The last folder is not there, or nothing can be saved in it."

    try_again_wanted = Signal()
    other_folder_wanted = Signal()

    def __init__(self, path: str, state: FolderState) -> None:
        super().__init__()
        self._state = state
        layout = self.form.content
        layout.addStretch()
        layout.addWidget(self.headline)
        self.card.show_folder(path, self.tr('You used this folder last.'))
        layout.addWidget(self.card)
        layout.addWidget(self.text)
        layout.addWidget(self.message)
        self.try_again_btn = button('try_again', self.tr('Try again'), 'refresh-cw', 'primary', is_large=True)
        self.try_again_btn.clicked.connect(self.try_again_wanted)
        self.other_btn = button('other_folder', self.tr('Other folder...'), is_large=True)
        self.other_btn.clicked.connect(self.other_folder_wanted)
        buttons = FlowRow()
        buttons.add(self.try_again_btn)
        buttons.add(self.other_btn)
        layout.addWidget(buttons)
        layout.addStretch()
        self._describe()
        self.try_again_btn.setFocus()

    def _describe(self) -> None:
        if self._state is FolderState.WRITE_PROTECTED:
            self.headline.setText(self.tr('Moodle-DL may not write to your folder'))
            self.text.setText(
                self.tr(
                    'Check the rights of the folder, or whether the drive is write protected. Moodle-DL has changed'
                    ' nothing.'
                )
            )
        else:
            self.headline.setText(self.tr('Your folder is not there'))
            self.text.setText(
                self.tr(
                    'Is it on a USB drive or an external disk? Then connect it and try again. If you have moved or'
                    ' renamed it, show Moodle-DL the new place. Moodle-DL has deleted nothing.'
                )
            )

    def show_failed_try(self, state: FolderState) -> None:
        self._state = state
        self._describe()
        if state is FolderState.WRITE_PROTECTED:
            text = self.tr('Moodle-DL still can not write to this folder.')
        else:
            text = self.tr('The folder is still not there.')
        self._show_message(text, 'error', self.try_again_btn)


class _PathButton(QPushButton):
    "Shortens a long path in its middle, because the end tells folders apart."

    def __init__(self, path: str) -> None:
        # Qt takes a single & for the mark of a key.
        super().__init__(path.replace('&', '&&'))
        self.setObjectName('used_folder')
        # Otherwise a button is never narrower than its whole text.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setAutoDefault(False)
        self.setToolTip(path)
        self.setAccessibleName(path)
        set_icon(self, 'folder')

    def _shortened_text(self) -> str:
        metrics = self.fontMetrics()
        path = self.text().replace('&&', '&')
        # Qt rounds the width of a text, so without two pixels more it shortens a path that fits.
        room = self.width() - self.sizeHint().width() + metrics.horizontalAdvance(path) + 2
        return metrics.elidedText(path, Qt.TextElideMode.ElideMiddle, room).replace('&', '&&')

    def minimumSizeHint(self) -> QSize:
        return QSize(min(self.sizeHint().width(), _MIN_LETTERS_OF_A_PATH * self.fontMetrics().averageCharWidth()), 0)

    def paintEvent(self, _event) -> None:
        style_option = QStyleOptionButton()
        self.initStyleOption(style_option)
        style_option.text = self._shortened_text()
        QStylePainter(self).drawControl(QStyle.ControlElement.CE_PushButton, style_option)
