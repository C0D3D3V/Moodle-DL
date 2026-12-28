"""Waits for the window and saves what it shows. Import it only after the environment is prepared."""

import sys
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLineEdit,
    QMainWindow,
    QTreeWidget,
    QTreeWidgetItemIterator,
    QWidget,
)

from moodle_dl.gui.theme import DARK, LIGHT, Colors, Theme

SECONDS_FOR_A_STEP = 30
NUMBER_OF_COLORS = 128
# Shown in place of the temporary folder.
SHOWN_FOLDER = '/home/robin/Moodle'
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
        self._real_folder = str(real_folder)
        self._errors: list[BaseException] = []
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

    def take(self, widget: QWidget, name: str, scroll: Callable[[], None] = lambda: None) -> None:
        "`scroll` shows the part of the page that matters. It is called in every size of the window."
        if self.wants(name):
            self._hide_real_folder(widget)
            self._take(widget, name, scroll)

    def _take(self, widget: QWidget, name: str, scroll: Callable[[], None]) -> None:
        raise NotImplementedError

    def take_dialog(
        self, open_dialog: Callable[[], None], name: str, prepare: Callable[[QDialog], None] = lambda _dialog: None
    ) -> None:
        def prepare_and_take(dialog: QDialog) -> None:
            prepare(dialog)
            self.take(dialog, name)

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
        if focused := widget.focusWidget():
            focused.clearFocus()
            self._settle()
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
            if self._real_folder in line.text():
                line.setText(self._shown_path(line.text()))
        for tree in widget.findChildren(QTreeWidget):
            items = QTreeWidgetItemIterator(tree)
            while item := items.value():
                for column in range(tree.columnCount()):
                    if self._real_folder in item.text(column):
                        item.setText(column, self._shown_path(item.text(column)))
                items += 1

    def _shown_path(self, path: str) -> str:
        return path.replace(self._real_folder, SHOWN_FOLDER).replace('\\', '/')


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
    "The pictures of the design page: every state in every theme, and each window in every size."

    def __init__(
        self, *args, themes: dict[str, Colors], sizes: dict[str, tuple[int, int]], name_of_dialogs: str
    ) -> None:
        """
        @param name_of_dialogs: In place of the name of a size, because a dialog finds its size by itself.
        """
        super().__init__(*args)
        self._name_of_dialogs = name_of_dialogs
        self._themes = themes
        self._sizes = sizes

    def wants(self, name: str) -> bool:
        return True

    def _take(self, widget: QWidget, name: str, scroll: Callable[[], None]) -> None:
        size_before = widget.size()
        sizes = self._sizes if isinstance(widget, QMainWindow) else {self._name_of_dialogs: size_before.toTuple()}
        for size_name, size in sizes.items():
            widget.resize(*size)
            self._settle()
            scroll()
            for theme_name, colors in self._themes.items():
                self._theme.use(colors)
                self._save(widget, f'{name}/{size_name}-{theme_name}')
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
