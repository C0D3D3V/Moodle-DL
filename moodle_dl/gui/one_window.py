"""
One window for each folder: a second start brings the first one to the front. This says nothing about who works in the
folder, see core/run_lock.py for that, so an open window holds up no run of cron.
"""

import hashlib
import logging
import sys
import time
from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import QObject, QStandardPaths, Qt, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QWidget

from moodle_dl.core.folder_choice import normal_path
from moodle_dl.error_text import describe_error
from moodle_dl.file_lock import FileLock, LeftoverFile

SECONDS_TO_ANSWER = 5
_SECONDS_BETWEEN_TRIES = 0.05


class Window(Enum):
    "Which window belongs to a folder"

    THIS_ONE = auto()
    # It has come to the front.
    ANOTHER_ONE = auto()
    DOES_NOT_ANSWER = auto()


class _Answer(Enum):
    GIVEN = auto()
    NOBODY_THERE = auto()
    NONE = auto()


class WindowOfAFolder(QObject):
    "The place of this window. It ends with the process, so a crash holds up nobody."

    # Another start wants to see this window.
    called = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._lock: FileLock | None = None
        self._server: QLocalServer | None = None
        self._leftover: LeftoverFile | None = None

    def take(self, folder: Path | None) -> Window:
        """
        Afterwards this window is no longer the one of its last folder, if the new one was free. Can take some seconds.
        @param folder: None for the window that still asks for the first folder
        """
        deadline = time.monotonic() + SECONDS_TO_ANSWER
        while True:
            if self.take_if_free(folder):
                return Window.THIS_ONE
            seconds_left = max(0.0, deadline - time.monotonic())
            answer = _ask_for_the_window(_name_of(folder), seconds_left)
            if answer is _Answer.GIVEN:
                return Window.ANOTHER_ONE
            if time.monotonic() >= deadline:
                if answer is _Answer.NOBODY_THERE and self._forget_a_crash(folder):
                    return Window.THIS_ONE
                return Window.DOES_NOT_ANSWER
            # The other window is just opening or closing.
            time.sleep(_SECONDS_BETWEEN_TRIES)

    def take_if_free(self, folder: Path | None) -> bool:
        "Also if nobody can know it, because the lock can not be created."
        lock = FileLock(folder_of_the_locks() / f'{_name_of(folder)}.lock')
        try:
            lock.path.parent.mkdir(parents=True, exist_ok=True)
            if not lock.try_acquire():
                self._leftover = lock.leftover
                return False
        except OSError as error:
            logging.warning('Two windows can open for the same folder: %s', describe_error(error))
        self.leave()
        self._lock = lock
        self._listen(_name_of(folder))
        return True

    def _forget_a_crash(self, folder: Path | None) -> bool:
        "Only on a drive without locks, where the file stays. No program answers for it any more."
        try:
            return self._leftover is not None and self._leftover.remove() and self.take_if_free(folder)
        except OSError:
            return False

    def _listen(self, name: str) -> None:
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._answer)
        # What a crash has left behind. The lock says that nobody uses it.
        QLocalServer.removeServer(name)
        if not self._server.listen(name):
            logging.warning('A second start can not find this window: %s', self._server.errorString())

    def _answer(self) -> None:
        while caller := self._server.nextPendingConnection():
            caller.disconnected.connect(caller.deleteLater)
            caller.write(b'here')
            # At once, because the window can close before it handles its next events.
            caller.flush()
            caller.disconnectFromServer()
            self.called.emit()

    def leave(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None
        if self._lock is not None:
            self._lock.release()
            self._lock = None


def folder_of_the_locks() -> Path:
    "On a drive of this computer, where locks work. The folder of the user can be anywhere, or not exist yet."
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))


def _name_of(folder: Path | None) -> str:
    # Windows has one list of these names for all users.
    place = f'{folder_of_the_locks()}\n{normal_path(folder) if folder else ""}'
    return f'moodle-dl-window-{hashlib.sha256(place.encode("utf-8", "surrogatepass")).hexdigest()[:16]}'


def _ask_for_the_window(name: str, seconds: float) -> _Answer:
    if sys.platform == 'win32':
        import ctypes

        # Otherwise only this new program may bring a window to the front.
        any_process = -1
        ctypes.windll.user32.AllowSetForegroundWindow(any_process)
    milliseconds = max(1, round(seconds * 1000))
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(milliseconds):
        return _Answer.NOBODY_THERE
    return _Answer.GIVEN if socket.waitForReadyRead(milliseconds) else _Answer.NONE


def bring_to_front(window: QWidget) -> None:
    # A question of the window stays above it.
    shown = QApplication.activeModalWidget() or window
    window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    shown.raise_()
    shown.activateWindow()
    # Some desktops do not let a program come to the front. Then its entry asks for attention.
    QApplication.alert(window)
