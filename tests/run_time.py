"""Tells work that grows with the length of a text from work that grows with its square."""

import time
from collections.abc import Callable

SHORT = 10_000
TIMES_LONGER = 8
# Eight times the work is usual, 64 times is the square.
MOST_TIMES_THE_WORK = 24
SECONDS_THAT_DO_NOT_MATTER = 0.2
# The clock for the computing time moves in steps of 16 ms on Windows.
SHORTEST_MEASUREMENT_SECONDS = 0.2
TRIES = 3

# Old releases of Python (3.11.3, 3.12.3) search the whole rest of a page for the end of each.
UNFINISHED_MARKUP = ('<a ', '<p class="x ', "<p class='x ", '</a ', '<!--', '<!x ', '<?', '<![x', '<a b=')


def check_that_work_grows_with_length(work: Callable[[int], object]) -> None:
    "@param work: Gets a number of characters"
    short_seconds = _mean_seconds_of(lambda: work(SHORT))
    limit = short_seconds * MOST_TIMES_THE_WORK + SECONDS_THAT_DO_NOT_MATTER
    long_seconds = []
    while len(long_seconds) < TRIES and not any(seconds <= limit for seconds in long_seconds):
        long_seconds.append(_seconds_of(lambda: work(SHORT * TIMES_LONGER)))

    assert min(long_seconds) <= limit, (
        f'{SHORT} characters took {short_seconds:.4f} s, so {SHORT * TIMES_LONGER} may take {limit:.2f} s,'
        f' but took {min(long_seconds):.2f} s'
    )


def _seconds_of(work: Callable[[], object]) -> float:
    "The computing time of this process, so other programs do not count"
    started = time.process_time()
    work()
    return time.process_time() - started


def _mean_seconds_of(work: Callable[[], object]) -> float:
    count = 0
    started = time.process_time()
    while (seconds := time.process_time() - started) < SHORTEST_MEASUREMENT_SECONDS:
        work()
        count += 1
    return seconds / count
