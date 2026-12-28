"""Waits for an event that really happens. The limits only end a test that hangs, so they have a wide margin."""

import asyncio
import time
from collections.abc import Callable

LIMIT_SECONDS = 30
_SECONDS_BETWEEN_LOOKS = 0.01


def wait_until(condition: Callable[[], object], limit_seconds: float = LIMIT_SECONDS) -> None:
    "For threads and other programs. In an event loop, use wait_until_async()."
    deadline = time.monotonic() + limit_seconds
    while not condition():
        assert time.monotonic() < deadline, f'It did not happen within {limit_seconds} seconds'
        time.sleep(_SECONDS_BETWEEN_LOOKS)


async def wait_until_async(condition: Callable[[], object], limit_seconds: float = LIMIT_SECONDS) -> None:
    async with asyncio.timeout(limit_seconds):
        while not condition():
            await asyncio.sleep(_SECONDS_BETWEEN_LOOKS)


async def wait_to_be_cancelled() -> None:
    "For work that never ends by itself, for example a server that does not answer."
    await asyncio.sleep(2 * LIMIT_SECONDS)
    raise AssertionError('Nobody has cancelled it')
