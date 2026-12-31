"""Waits for the window and saves what it shows. Import it only after the environment is prepared."""

import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Container, Iterator
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QToolButton,
    QTreeView,
    QTreeWidget,
    QTreeWidgetItemIterator,
    QWidget,
)

from gui_pictures.states import all_states
from moodle_dl.gui.theme import DARK, LIGHT, Theme
from moodle_dl.gui.widgets.adaptive import TextLabel

SECONDS_FOR_A_STEP = 30
NUMBER_OF_COLORS = 128
# Shown in place of the temporary folder.
SHOWN_HOME = '/home/robin'
SHOWN_FOLDER = f'{SHOWN_HOME}/Moodle'
PICTURES_OF_THE_GUIDE = {
    'login',
    'courses',
    'course-options',
    'what-to-download',
    'seen-by-teachers',
    'found-files',
    'ticked-file',
    'downloading',
    'failed-file',
    'full-scan',
    'missing-files',
    'outdated-copies',
    'settings',
    'notifications',
}
ALSO_DARK = {'found-files'}


class Camera:
    "Drives the window. A subclass decides which pictures it takes, and in which themes and sizes."

    def __init__(self, app: QApplication, theme: Theme, out: Path, real_folder: Path) -> None:
        self.pictures: list[Path] = []
        self._app = app
        self._theme = theme
        self._out = out
        self._real_folder = real_folder
        # Its random name finds the folder in every spelling, and also what lies beside it.
        self._name_of_the_temporary_folder = real_folder.parent.name
        self._known_states = all_states()
        self._errors: list[BaseException] = []
        self._focused: QWidget | None = None
        # PySide6 goes on after an error in a slot, so the next wait raises it again.
        sys.excepthook = self._note_error

    def _note_error(self, kind: type[BaseException], error: BaseException, traceback) -> None:
        self._errors.append(error)
        sys.__excepthook__(kind, error, traceback)

    def wait_until(self, is_reached: Callable[[], bool], what: str) -> None:
        deadline = time.monotonic() + SECONDS_FOR_A_STEP
        while not is_reached():
            if self._errors:
                raise self._errors[0]
            if time.monotonic() > deadline:
                raise TimeoutError(f'Waited too long for: {what}')
            self._app.processEvents()
            time.sleep(0.01)

    def wants(self, name: str) -> bool:
        "Whether somebody needs the picture, so that the way to its state is worth going."
        raise NotImplementedError

    def take(
        self,
        widget: QWidget,
        name: str,
        scroll: Callable[[], None] = lambda: None,
        focused: QWidget | None = None,
    ) -> None:
        """
        @param scroll: Shows the part of the page that matters. It is called in every size of the window.
        @param focused: Has the focus in the picture. Otherwise no control has it.
        """
        if name not in self._known_states:
            raise ValueError(f'The state "{name}" is missing in states.json')
        if self.wants(name):
            self._hide_real_folder(widget)
            self._focused = focused
            self._take(widget, name, scroll)

    def take_dialog(
        self,
        open_dialog: Callable[[], None],
        name: str,
        prepare: Callable[[QDialog], None] = lambda _dialog: None,
        has_focus: bool = False,
    ) -> None:
        def prepare_and_take(dialog: QDialog) -> None:
            prepare(dialog)
            self.take(dialog, name, focused=dialog.focusWidget() if has_focus else None)

        self.close_dialog(open_dialog, prepare_and_take)

    def close_dialog(
        self,
        open_dialog: Callable[[], None],
        look_at: Callable[[QDialog], None] = lambda _dialog: None,
        is_accepted: bool = False,
    ) -> None:
        "A dialog holds up the caller until it is closed, so a timer looks at it."
        was_closed = False
        timer = QTimer()

        def look_and_close() -> None:
            nonlocal was_closed
            dialog = self._app.activeModalWidget()
            if dialog is None:
                return
            timer.stop()
            try:
                look_at(dialog)
            finally:
                was_closed = True
                dialog.accept() if is_accepted else dialog.reject()

        timer.timeout.connect(look_and_close)
        timer.start(20)
        open_dialog()
        self.wait_until(lambda: was_closed, 'a dialog')

    def _save(self, widget: QWidget, name: str) -> None:
        self._settle()
        if self._focused is not None:
            widget.activateWindow()
            self._focused.setFocus()
        elif focused := widget.focusWidget():
            focused.clearFocus()
        self._settle()
        self.wait_until(lambda: not _fades_a_clear_button(widget), 'the button that clears a field')
        picture = widget.grab()
        painter = QPainter(picture)
        painter.setPen(QColor(self._theme.colors.control))
        painter.drawRect(QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5))
        painter.end()
        path = self._out / f'{name}.png'
        path.parent.mkdir(parents=True, exist_ok=True)
        if not self._write(picture.toImage(), path):
            raise OSError(f'{path} could not be written')
        self.pictures.append(path)

    @staticmethod
    def _write(image: QImage, path: Path) -> bool:
        return _with_few_colors(image).save(str(path))

    def _settle(self) -> None:
        "The layout moves widgets only when it handles its events, and some of them lead to more."
        for _ in range(20):
            self._app.processEvents()

    def _hide_real_folder(self, widget: QWidget) -> None:
        for line in widget.findChildren(QLineEdit):
            if self._is_real(line.text()):
                line.setText(self._shown_path(line.text()))
        for text_field in widget.findChildren(QPlainTextEdit):
            if self._is_real(text_field.toPlainText()):
                text_field.setPlainText(self._shown_path(text_field.toPlainText()))
        for tree in widget.findChildren(QTreeWidget):
            items = QTreeWidgetItemIterator(tree)
            while item := items.value():
                for column in range(tree.columnCount()):
                    if self._is_real(item.text(column)):
                        item.setText(column, self._shown_path(item.text(column)))
                items += 1
        for shown in (*widget.findChildren(TextLabel), *widget.findChildren(QPushButton, 'used_folder')):
            if self._is_real(shown.text()):
                shown.setText(self._shown_path(shown.text()))
        if any(self._is_real(text) for text in _shown_texts(widget)):
            raise ValueError(f'The picture would show {self._real_folder}')

    def _is_real(self, text: str) -> bool:
        return self._name_of_the_temporary_folder in text

    def _shown_path(self, text: str) -> str:
        # As the system writes it, as an error quotes it on Windows, and with "/".
        for folder, shown in ((self._real_folder, SHOWN_FOLDER), (self._real_folder.parent, SHOWN_HOME)):
            for spelling in (str(folder), repr(str(folder))[1:-1], folder.as_posix()):
                text = text.replace(spelling, shown)
        return re.sub(r'\\+', '/', text)


class GuideCamera(Camera):
    "The pictures of the README and the guide: light, one of them dark too, in the size of the window."

    def __init__(self, *args, all_dark: bool) -> None:
        super().__init__(*args)
        self._all_dark = all_dark

    def wants(self, name: str) -> bool:
        return name in PICTURES_OF_THE_GUIDE

    def _take(self, widget: QWidget, name: str, scroll: Callable[[], None]) -> None:
        self._settle()
        scroll()
        if name in ALSO_DARK or self._all_dark:
            self._theme.use(DARK)
            self._save(widget, f'{name}-dark')
        self._theme.use(LIGHT)
        self._save(widget, f'{name}-light')


class DesignCamera(Camera):
    "The pictures of the pages: these states in one theme, and each window in every size."

    def __init__(
        self,
        *args,
        name_of_theme: str,
        sizes: dict[str, tuple[int, int]],
        name_of_dialogs: str,
        states: Container[str],
    ) -> None:
        """
        @param name_of_dialogs: In place of the name of a size, because a dialog finds its size by itself.
        @param states: Only these get a picture.
        """
        super().__init__(*args)
        self._name_of_dialogs = name_of_dialogs
        self._name_of_theme = name_of_theme
        self._sizes = sizes
        self._states = states

    def wants(self, name: str) -> bool:
        "Always, because a state that gets a picture can lie behind one that gets none."
        return True

    def _take(self, widget: QWidget, name: str, scroll: Callable[[], None]) -> None:
        if name not in self._states:
            return
        size_before = widget.size()
        sizes = self._sizes if isinstance(widget, QMainWindow) else {self._name_of_dialogs: size_before.toTuple()}
        for size_name, size in sizes.items():
            widget.resize(*size)
            self._settle()
            scroll()
            self._save(widget, f'{name}/{size_name}-{self._name_of_theme}')
        widget.resize(size_before)

    @staticmethod
    def _write(image: QImage, path: Path) -> bool:
        # Only read once more by the script that puts them together, so a fast compression is enough.
        return image.save(str(path), 'png', 80)


def _with_few_colors(image: QImage) -> QImage:
    "Makes the file two thirds smaller, and nobody sees a difference."
    pixels = memoryview(image.convertToFormat(QImage.Format.Format_RGB32).constBits()).cast('I')
    palette = [color for color, _number in Counter(pixels).most_common(NUMBER_OF_COLORS)]
    nearest_color = Qt.ImageConversionFlag.ThresholdDither | Qt.ImageConversionFlag.AvoidDither
    return image.convertToFormat(QImage.Format.Format_Indexed8, palette, nearest_color)


def _fades_a_clear_button(top: QWidget) -> bool:
    "Qt fades the button in with the first letter of a field and out with the last one."
    for field in (*top.findChildren(QLineEdit), *([top] if isinstance(top, QLineEdit) else [])):
        for button in field.findChildren(QToolButton):
            action = button.defaultAction()
            # The name that Qt gives it. PySide6 6.5 does not show the animation itself.
            if action is not None and action.objectName() == '_q_qlineeditclearaction':
                if button.property('opacity') != (1 if field.text() else 0):
                    return True
    return False


def _shown_texts(top: QWidget) -> Iterator[str]:
    for widget in (top, *top.findChildren(QWidget)):
        if isinstance(widget, (QAbstractButton, QLabel, QLineEdit)):
            yield widget.text()
        elif isinstance(widget, (QPlainTextEdit, QTextEdit)):
            yield widget.toPlainText()
        elif isinstance(widget, QComboBox):
            yield widget.currentText()
        elif isinstance(widget, QAbstractItemView) and widget.model() is not None:
            yield from _texts_in(widget, QModelIndex())


def _texts_in(view: QAbstractItemView, parent: QModelIndex) -> Iterator[str]:
    model = view.model()
    # PySide6 hides columnCount() of a list.
    number_of_columns = 1 if isinstance(model, QAbstractListModel) else model.columnCount(parent)
    for row in range(model.rowCount(parent)):
        for column in range(number_of_columns):
            yield str(model.index(row, column, parent).data() or '')
        if isinstance(view, QTreeView):
            yield from _texts_in(view, model.index(row, 0, parent))
