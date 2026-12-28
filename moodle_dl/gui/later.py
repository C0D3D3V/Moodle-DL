from collections.abc import Callable

import shiboken6
from PySide6.QtCore import QObject, QTimer


def call_later(owner: QObject, function: Callable[[], None]) -> None:
    "Calls the function after the current events, unless `owner` is gone by then. PySide6 6.5 has no such singleShot()."
    QTimer.singleShot(0, lambda: function() if shiboken6.isValid(owner) else None)
