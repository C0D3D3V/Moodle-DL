"""The questions about a folder that was moved, if the program can not know what the user wants."""

from enum import Enum, auto

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QWidget

from moodle_dl.core.moved_folder import Move, MoveKind
from moodle_dl.gui.dialogs.confirm import choose


class MoveAnswer(Enum):
    NOT_NOW = auto()
    CHECK_AGAIN = auto()
    USE_FILES_HERE = auto()


def ask_about_move(parent: QWidget, move: Move) -> MoveAnswer:
    translate = QCoreApplication.translate
    if move.kind is MoveKind.TWO_PLACES:
        title = translate('MovedFolder', 'Your files are in two places')
        text = translate(
            'MovedFolder',
            'In {} and in this folder, {}. Nothing has been changed yet. Should Moodle-DL go on with the files in this'
            ' folder? Those in the other one stay as they are.',
        ).format(move.old_folder, move.new_folder)
        actions = {'use_files_here': translate('MovedFolder', 'Use this folder')}
    else:
        title = translate('MovedFolder', 'Many files are not in this folder')
        text = translate(
            'MovedFolder',
            'Moodle-DL finds {} of {} files here. Nothing has been changed yet. If you have moved the folder only in'
            ' part, move the rest too and check again. Otherwise go on with the files that are here. The others then'
            ' stand under "Missing files".',
        ).format(move.found_files, move.listed_files)
        actions = {
            'check_again': translate('MovedFolder', 'Check again'),
            'use_files_here': translate('MovedFolder', 'Go on with these'),
        }
    pressed = choose(parent, title, text, translate('MovedFolder', 'Not now'), actions)
    return {'check_again': MoveAnswer.CHECK_AGAIN, 'use_files_here': MoveAnswer.USE_FILES_HERE}.get(
        pressed, MoveAnswer.NOT_NOW
    )
