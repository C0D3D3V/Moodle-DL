import gc

from PySide6.QtCore import QObject, QTimer

_MILLISECONDS_BETWEEN_COLLECTIONS = 1000
_YOUNG_COLLECTIONS_BEFORE_A_MIDDLE_ONE = 10
_YOUNG_COLLECTIONS_BEFORE_A_FULL_ONE = 100


class MainThreadCollector(QObject):
    """
    Python collects garbage in the thread that happens to need memory, mostly in that of a scan or a download. If the
    garbage holds Qt objects, for example of a closed dialog, they are destroyed there beside the main thread, and that
    can crash the process. So only the main thread collects.
    """

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._collections = 0
        gc.disable()
        timer = QTimer(self)
        timer.timeout.connect(self._collect)
        timer.start(_MILLISECONDS_BETWEEN_COLLECTIONS)

    def _collect(self) -> None:
        self._collections += 1
        if self._collections % _YOUNG_COLLECTIONS_BEFORE_A_FULL_ONE == 0:
            gc.collect(2)
        elif self._collections % _YOUNG_COLLECTIONS_BEFORE_A_MIDDLE_ONE == 0:
            gc.collect(1)
        else:
            gc.collect(0)
