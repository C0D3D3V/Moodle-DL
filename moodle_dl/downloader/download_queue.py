from collections import deque
from collections.abc import Collection, Iterable

from moodle_dl.downloader.task import Task
from moodle_dl.run_options import DownloadLimits


class DownloadQueue:
    """
    Decides which download starts next. If large files have a lower limit, small ones take the free places while they
    wait: small files mostly wait for the server, and large ones occupy a process of the server until they are sent.
    """

    def __init__(self, tasks: Iterable[Task], limits: DownloadLimits):
        self._limits = limits
        self._waiting_small: deque[Task] = deque()
        self._waiting_large: deque[Task] = deque()
        for task in tasks:
            (self._waiting_small if task.is_small else self._waiting_large).append(task)

    def take_next(self, running: Collection[Task]) -> Task | None:
        "@return: The first task in the original order that may run beside the others, None if there is none"
        if len(running) >= self._limits.all_files:
            return None
        candidates = [self._waiting_small]
        if sum(not task.is_small for task in running) < self._limits.large_files:
            candidates.append(self._waiting_large)
        candidates = [waiting for waiting in candidates if waiting]
        return min(candidates, key=lambda waiting: waiting[0].task_id).popleft() if candidates else None
