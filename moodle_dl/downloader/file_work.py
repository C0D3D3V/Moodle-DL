"""
Work with files in threads. Nobody can end a thread, so a task that is stopped waits for it: only then it can remove its
files and give their paths back. Otherwise the thread could empty or replace the old version of a file.
"""

import asyncio
import contextlib
import threading
from collections.abc import AsyncIterator, Callable
from concurrent.futures import Executor
from typing import IO, Any, TypeVar

T = TypeVar('T')


async def wait_for_thread(work: asyncio.Future[T], request_end: Callable[[], None] = lambda: None) -> T:
    """
    @param work: No asyncio.Task, because asyncio.run() cancels all tasks at its end, and the thread would go on alone
    @param request_end: Is called once if the task is cancelled. The task still waits, also if it is cancelled again.
    """
    was_cancelled = False
    while not work.done():
        try:
            await asyncio.wait([work])
        except asyncio.CancelledError:
            if not was_cancelled:
                was_cancelled = True
                request_end()
    if was_cancelled:
        if not work.cancelled():
            # Otherwise asyncio logs that nobody has asked for the error.
            work.exception()
        raise asyncio.CancelledError
    return work.result()


async def finish_in_thread(
    function: Callable[..., T],
    *args: Any,
    executor: Executor | None = None,
    request_end: Callable[[], None] = lambda: None,
) -> T:
    "If the task is cancelled, a function that has not started yet never starts. See wait_for_thread() for the rest."
    # Whoever takes it first decides whether the function runs. The future does not tell, because asyncio can cancel it
    # also while the thread already works.
    decision = threading.Lock()

    def run() -> T | None:
        return function(*args) if decision.acquire(blocking=False) else None

    def end() -> None:
        if decision.acquire(blocking=False):
            work.cancel()
        else:
            request_end()

    work = asyncio.get_running_loop().run_in_executor(executor, run)
    return await wait_for_thread(work, end)


@contextlib.asynccontextmanager
async def open_in_thread(path: str, mode: str, **options: Any) -> AsyncIterator[IO]:
    "The file is closed at the end of the block in any case. Write with finish_in_thread(file.write, ...)."
    file: IO | None = None

    def open_file() -> None:
        # Not returned, because a task that is stopped gets no result, but has to close the file.
        nonlocal file
        file = open(path, mode, **options)

    try:
        await finish_in_thread(open_file)
        yield file
    finally:
        if file is not None and not file.closed:
            try:
                await finish_in_thread(file.close)
            finally:
                # A second stop can keep the thread from starting.
                file.close()


def is_start_of(path: str, other_path: str) -> bool:
    with open(path, 'rb') as file, open(other_path, 'rb') as other_file:
        while piece := file.read(1024 * 1024):
            if piece != other_file.read(len(piece)):
                return False
    return True
