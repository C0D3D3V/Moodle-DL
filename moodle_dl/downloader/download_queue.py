from collections import deque
from collections.abc import Collection, Iterable

from moodle_dl.downloader.task import Task
from moodle_dl.run_options import MAX_LARGE_DOWNLOADS, MAX_SMALL_DOWNLOADS


class DownloadQueue:
    """
    Decides which download starts next. Without a number of the user, small files take the free places while large ones
    wait: small files mostly wait for the server, and large ones occupy a process of the server until they are sent.
    """

    def __init__(self, tasks: Iterable[Task], max_parallel_downloads: int | None):
        "@param max_parallel_downloads: None limits small and large files separately"
        self._max_running = max_parallel_downloads or MAX_SMALL_DOWNLOADS
        self._max_running_large = max_parallel_downloads or MAX_LARGE_DOWNLOADS
        self._waiting_small: deque[Task] = deque()
        self._waiting_large: deque[Task] = deque()
        for task in tasks:
            (self._waiting_small if task.is_small else self._waiting_large).append(task)

    def take_next(self, running: Collection[Task]) -> Task | None:
        "@return: The first task in the original order that may run beside the others, None if there is none"
        if len(running) >= self._max_running:
            return None
        candidates = [self._waiting_small]
        if sum(not task.is_small for task in running) < self._max_running_large:
            candidates.append(self._waiting_large)
        candidates = [waiting for waiting in candidates if waiting]
        return min(candidates, key=lambda waiting: waiting[0].task_id).popleft() if candidates else None
