"""
One window for each folder: a second start brings the first one to the front. This says nothing about who works in the
folder, see core/run_lock.py for that, so an open window holds up no run of cron.
"""

import hashlib
import logging
import sys
import time
from collections.abc import Callable
from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import QObject, QStandardPaths, Qt
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QWidget

from moodle_dl.core.folder_choice import normal_path
from moodle_dl.error_text import describe_error
from moodle_dl.file_lock import FileLock
from moodle_dl.gui.later import call_later

SECONDS_TO_ANSWER = 5
# While it starts, a window does not answer yet. A computer can be busy then.
SECONDS_TO_START = 60
_SECONDS_BETWEEN_TRIES = 0.05
# From its first event on. Usually the first painting comes in this time. It can take longer than SECONDS_TO_ANSWER.
MILLISECONDS_BEFORE_IT_LISTENS = 500


class Window(Enum):
    "Which window belongs to a folder"

    THIS_ONE = auto()
    # It has come to the front.
    ANOTHER_ONE = auto()
    DOES_NOT_ANSWER = auto()


class _Answer(Enum):
    GIVEN = auto()
    # It still starts, or it has just closed.
    NOBODY_LISTENS = auto()
    NONE = auto()


class WindowOfAFolder(QObject):
    "The place of this window. It ends with the process, so a crash holds up nobody."

    def __init__(self) -> None:
        super().__init__()
        self._name: str | None = None
        self._lock: FileLock | None = None
        self._server: QLocalServer | None = None
        self._come_to_front: Callable[[], None] | None = None

    def take(self, folder: Path | None, seconds_to_start: float | None = None) -> Window:
        """
        Afterwards this window is no longer the one of its last folder, if the new one was free. Blocks while it waits.
        @param folder: None for the window that still asks for the first folder
        @param seconds_to_start: How long another window may still start, SECONDS_TO_START if None
        """
        if seconds_to_start is None:
            seconds_to_start = SECONDS_TO_START
        began = time.monotonic()
        while not self.take_if_free(folder):
            answer = _ask_for_the_window(_name_of(folder))
            if answer is _Answer.GIVEN:
                return Window.ANOTHER_ONE
            if answer is _Answer.NONE:
                return Window.DOES_NOT_ANSWER
            if time.monotonic() - began >= seconds_to_start:
                return Window.DOES_NOT_ANSWER
            time.sleep(_SECONDS_BETWEEN_TRIES)
        return Window.THIS_ONE

    def take_if_free(self, folder: Path | None) -> bool:
        "@return: True also if this window already has the folder, or if nobody can know whose it is"
        name = _name_of(folder)
        if name == self._name:
            return True
        lock = FileLock(folder_of_the_windows() / f'{name}.lock')
        try:
            lock.path.parent.mkdir(parents=True, exist_ok=True)
            if not lock.try_acquire():
                if lock.leftover is None:
                    return False
                logging.warning('Two windows can open for the same folder: this drive knows no locks')
        except OSError as error:
            logging.warning('Two windows can open for the same folder: %s', describe_error(error))
        self.leave()
        self._name, self._lock = name, lock
        self._listen_soon()
        return True

    def answer_calls(self, come_to_front: Callable[[], None]) -> None:
        "Before that, another start waits, because the window can not be shown yet."
        self._come_to_front = come_to_front
        self._listen_soon()

    def _listen_soon(self) -> None:
        "Only when the window handles its events, so that a caller can tell a slow start from a window that hangs."
        name = self._name
        if name is not None and self._come_to_front is not None:
            # The time begins only with the first event, because building the window can take longer.
            call_later(self, lambda: call_later(self, lambda: self._listen(name), MILLISECONDS_BEFORE_IT_LISTENS))

    def _listen(self, name: str) -> None:
        if name != self._name or self._server is not None:
            return
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._answer)
        # What a crash has left behind. The lock says that nobody uses it.
        QLocalServer.removeServer(_address_of(name))
        if not self._server.listen(_address_of(name)):
            logging.warning('A second start can not find this window: %s', self._server.errorString())
            # Otherwise a second start would wait for a window that never answers.
            self._lock.release()

    def _answer(self) -> None:
        caller = self._server.nextPendingConnection()
        # Only the caller ends the connection: Windows throws away what the other side has not read yet.
        caller.disconnected.connect(caller.deleteLater)
        caller.write(b'here')
        caller.flush()
        self._come_to_front()

    def leave(self) -> None:
        self._name = None
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None
        if self._lock is not None:
            self._lock.release()
            self._lock = None


def folder_of_the_windows() -> Path:
    "Not the folder of the courses: it can lie on a drive without locks, or not exist yet."
    places = QStandardPaths.StandardLocation
    of_the_user = QStandardPaths.writableLocation(places.AppLocalDataLocation)
    if sys.platform.startswith('linux'):
        # On this computer also if the home folder is on a network drive, and closed to other users.
        return Path(QStandardPaths.writableLocation(places.RuntimeLocation) or of_the_user) / 'moodle-dl'
    return Path(of_the_user)


def _name_of(folder: Path | None) -> str:
    # Windows has one list of these names for all users.
    place = f'{folder_of_the_windows()}\n{normal_path(folder) if folder else ""}'
    return f'moodle-dl-window-{hashlib.sha256(place.encode("utf-8", "surrogatepass")).hexdigest()[:16]}'


def _address_of(name: str) -> str:
    # Elsewhere Qt chooses a place that belongs to the user.
    return str(folder_of_the_windows() / name) if sys.platform.startswith('linux') else name


def _ask_for_the_window(name: str) -> _Answer:
    if sys.platform == 'win32':
        import ctypes

        # Otherwise only this new program may bring a window to the front.
        any_process = -1
        ctypes.windll.user32.AllowSetForegroundWindow(any_process)
    milliseconds = round(SECONDS_TO_ANSWER * 1000)
    socket = QLocalSocket()
    socket.connectToServer(_address_of(name))
    if not socket.waitForConnected(milliseconds):
        return _Answer.NOBODY_LISTENS
    if socket.waitForReadyRead(milliseconds):
        return _Answer.GIVEN
    is_closed = socket.state() == QLocalSocket.LocalSocketState.UnconnectedState
    return _Answer.NOBODY_LISTENS if is_closed else _Answer.NONE


def bring_to_front(window: QWidget) -> None:
    # A question of the window stays above it.
    shown = QApplication.activeModalWidget() or window
    window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    shown.raise_()
    shown.activateWindow()
    # Some desktops do not let a program come to the front. Then its entry asks for attention.
    QApplication.alert(window)
