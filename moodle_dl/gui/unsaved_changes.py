"""
What was changed on a page and not saved. Whoever leaves the page is asked once, so at most the open page has unsaved
changes.
"""

from dataclasses import dataclass
from typing import Protocol

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QPushButton, QRadioButton, QSpinBox, QTextEdit, QWidget

from moodle_dl.gui.dialogs.confirm import choose


class PlaceWithChanges(Protocol):
    "A page, or a part of it that has a button of its own for saving."

    save_btn: QPushButton

    def has_unsaved_changes(self) -> bool:
        "Whether it shows other values than those that were loaded or saved last"

    def describe_unsaved_changes(self, is_closing: bool) -> str:
        "@param is_closing: Whether the window closes or the user logs out, so that nothing follows on another page"

    def save(self) -> bool:
        "Like its button, but without a message about the success. @return: False if it shows an error"

    def discard_changes(self) -> None:
        "Shows what is saved."


@dataclass(frozen=True)
class LeavingWords:
    keep: str
    leave: str
    save: str
    # Of another question that is asked together with this one
    title: str = ''
    text: str = ''
    is_closing: bool = True


def describe_loss(name: str) -> str:
    return QCoreApplication.translate(
        'UnsavedChanges', 'Not saved yet: {}. Without saving, your changes are lost.'
    ).format(name)


def words_for_leaving() -> LeavingWords:
    translate = QCoreApplication.translate
    return LeavingWords(
        translate('UnsavedChanges', 'Stay here'),
        translate('UnsavedChanges', 'Do not save'),
        translate('UnsavedChanges', 'Save'),
        is_closing=False,
    )


def words_for_closing() -> LeavingWords:
    translate = QCoreApplication.translate
    return LeavingWords(
        translate('UnsavedChanges', 'Stay here'),
        translate('UnsavedChanges', 'Close without saving'),
        translate('UnsavedChanges', 'Save and close'),
    )


def settle_changes(parent: QWidget, place: PlaceWithChanges, words: LeavingWords) -> bool:
    """
    Asks only if something is unsaved, and saves if the user wants that.
    @return: Whether the way is free. Otherwise everything is as before, or the place shows why it could not save.
    """
    if not place.has_unsaved_changes():
        return True
    title = words.title or QCoreApplication.translate('UnsavedChanges', 'Save your changes?')
    text = f'{words.text} {place.describe_unsaved_changes(words.is_closing)}'.strip()
    answer = choose(parent, title, text, words.keep, {'do_not_save': words.leave, 'save': words.save})
    if answer == 'save':
        focused = parent.window().focusWidget()
        # Where it stays if saving fails. An empty field takes it over.
        place.save_btn.setFocus()
        if not place.save():
            return False
        if focused is not None:
            focused.setFocus()
        return True
    if answer == 'do_not_save' and not words.is_closing:
        place.discard_changes()
    return answer is not None


def values_of_controls(parent: QWidget) -> list:
    "To compare them later. Buttons that only open an explanation are no values."
    values = []
    for control in parent.findChildren(QWidget):
        if isinstance(control, (QCheckBox, QRadioButton)):
            values.append(control.isChecked())
        elif isinstance(control, QSpinBox):
            values.append(control.value())
        elif isinstance(control, QLineEdit) and not isinstance(control.parent(), QSpinBox):
            values.append(control.text())
        elif isinstance(control, QTextEdit):
            values.append(control.toPlainText())
        elif isinstance(control, QComboBox):
            values.append(control.currentIndex())
    return values
