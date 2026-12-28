"""Tells work that grows with the length of a text from work that grows with its square."""

import time
from collections.abc import Callable

SHORT = 10_000
TIMES_LONGER = 8
# Eight times the work is usual, 64 times is the square. A busy computer can not reach the limit in between, because
# only the computing time of this process counts.
MOST_TIMES_THE_WORK = 24
SECONDS_THAT_DO_NOT_MATTER = 0.1


def check_that_work_grows_with_length(work: Callable[[int], object]) -> None:
    "@param work: Gets a number of characters"
    short = _computing_seconds(lambda: work(SHORT))
    long = _computing_seconds(lambda: work(SHORT * TIMES_LONGER))

    assert long <= short * MOST_TIMES_THE_WORK + SECONDS_THAT_DO_NOT_MATTER


def _computing_seconds(work: Callable[[], object]) -> float:
    started = time.process_time()
    work()
    return time.process_time() - started
