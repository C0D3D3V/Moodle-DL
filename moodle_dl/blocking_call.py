import asyncio
import contextlib
import threading
from collections.abc import Callable
from typing import TypeVar

T = TypeVar('T')


async def wait_for_blocking_call(call: Callable[[], T]) -> T:
    """
    Only for calls that change nothing: if the task is cancelled, nobody waits for the call any more, and it ends by
    itself some time later. Its late answer can still be written to responses.log. asyncio.to_thread() is no
    replacement, because asyncio.run() waits for its threads.
    """
    loop = asyncio.get_running_loop()
    result: asyncio.Future[T] = loop.create_future()

    def settle(set_result: Callable[[object], None], value: object) -> None:
        if not result.done():
            set_result(value)

    def run() -> None:
        try:
            outcome = result.set_result, call()
        except BaseException as error:
            outcome = result.set_exception, error
        # The loop is closed if nobody waited.
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(settle, *outcome)

    threading.Thread(target=run, name='blocking call', daemon=True).start()
    return await result
