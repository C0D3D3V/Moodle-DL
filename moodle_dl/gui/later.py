from collections.abc import Callable

import shiboken6
from PySide6.QtCore import QObject, QTimer


def call_later(owner: QObject, function: Callable[[], None], milliseconds: int = 0) -> None:
    """
    Calls the function after the current events and `milliseconds`, unless `owner` is gone by then. PySide6 6.5 has no
    such singleShot().
    """
    QTimer.singleShot(milliseconds, lambda: function() if shiboken6.isValid(owner) else None)
