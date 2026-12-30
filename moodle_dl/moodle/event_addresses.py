"""
What the address of an event of the calendar tells. The file name of an event holds the local time of the computer that
saved it. Its start and its id are the same everywhere. Entries of older versions have no address.
"""

import re
from datetime import datetime
from functools import lru_cache
from urllib.parse import parse_qs, urlsplit

from moodle_dl.file_naming import NAMING_IN_LISTS
from moodle_dl.types import File, MoodleURL

_LOCAL_TIME_IN_NAME = re.compile(r'(\d{4})\.(\d\d)\.(\d\d)\D(\d\d)\D(\d\d)')
_FRAGMENT = 'event_'


def build_event_address(moodle_url: MoodleURL, start: int, event_id: int | None) -> str:
    fragment = '' if event_id is None else f'#{_FRAGMENT}{event_id}'
    return f'{moodle_url.url_for_links}calendar/view.php?view=day&time={start}{fragment}'


def parse_event_id(event: File) -> int | None:
    return _parse_address(str(event.content_fileurl))[1]


@lru_cache(maxsize=10_000)
def _parse_address(address: str) -> tuple[int | None, int | None]:
    "@return: The start in Unix seconds and the id"
    try:
        parts = urlsplit(address)
        start = int(parse_qs(parts.query)['time'][0])
    except (KeyError, ValueError):
        return None, None
    event_id = parts.fragment.removeprefix(_FRAGMENT)
    return start, int(event_id) if event_id.isdecimal() else None


def name_as_today(event: File) -> str:
    return _cut_as_today(str(event.content_filename))


@lru_cache(maxsize=10_000)
def _cut_as_today(name: str) -> str:
    "Older versions cut long names later."
    return NAMING_IN_LISTS.truncate(name, is_file=False)


def name_on_this_computer(event: File) -> str:
    """
    @return: The name with the local time here. An entry without an address keeps the time in its name, because nothing
        tells whether it is from another time zone.
    """
    local_time = r'\1.\2.\3 \4:\5'
    start, _ = _parse_address(str(event.content_fileurl))
    if start is not None:
        try:
            local_time = datetime.fromtimestamp(start).strftime('%Y.%m.%d %H:%M')
        except (ValueError, OverflowError, OSError):
            pass
    return _LOCAL_TIME_IN_NAME.sub(local_time, name_as_today(event), count=1)
