from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal

from moodle_dl.gui.workers import AsyncWorker


class WorkerSlot(QObject):
    """
    Runs the workers of one page or dialog, one after the other. Only the current worker reaches the page: a result
    of a worker that was replaced or dropped is ignored, also if it is already on its way.
    """

    # No worker of this slot runs any more.
    ended = Signal()

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._current: AsyncWorker | None = None
        self._handlers: dict[str, Callable] = {}
        self._running: set[AsyncWorker] = set()
        self._is_shut_down = False

    @property
    def is_running(self) -> bool:
        "Also true for a dropped worker, because it can still use the database and the folders."
        return bool(self._running)

    def start(self, worker: AsyncWorker, handlers: dict[str, Callable]) -> None:
        "`handlers` has the names of the signals of the worker."
        if self._is_shut_down:
            return
        self._current = worker
        self._handlers = handlers
        self._running.add(worker)
        for signal_name in handlers:
            getattr(worker, signal_name).connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self._end, Qt.ConnectionType.QueuedConnection)
        worker.start()

    def leave(self) -> None:
        "Ends the work as soon as possible, without waiting for it, see AsyncWorker.leave()."
        for worker in self._running:
            worker.leave()

    def drop(self) -> None:
        "The worker goes on, but nobody waits for its result."
        self._current = None
        self._handlers = {}

    def cancel(self) -> None:
        for worker in self._running:
            worker.cancel()

    def shut_down(self) -> None:
        "The window closes: no result arrives and no worker starts any more."
        self._is_shut_down = True
        self.drop()
        self.blockSignals(True)

    def _deliver(self, *results) -> None:
        worker = self.sender()
        if worker is None or worker is not self._current:
            return
        signal_name = worker.metaObject().method(self.senderSignalIndex()).name().data().decode()
        self._handlers[signal_name](*results)

    def _end(self) -> None:
        self._running.discard(self.sender())
        if not self._running:
            self.ended.emit()
