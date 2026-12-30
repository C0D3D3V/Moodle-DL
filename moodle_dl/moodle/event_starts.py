"""
When the events of the calendar start. The file name of an event holds its local time, so it depends on the time zone of
the computer that saved it. The start does not, and it is part of the address of an event.

Entries of older versions have no address. The unchanged events show how far the clock of the computer that saved them
was ahead of the clock here.
"""

import re
from collections import defaultdict
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from functools import lru_cache
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

from moodle_dl.file_naming import NAMING_IN_LISTS
from moodle_dl.moodle.event_pages import EventPages
from moodle_dl.types import File, MoodleURL

_LOCAL_TIME_IN_NAME = re.compile(r'(\d{4})\.(\d\d)\.(\d\d)\D(\d\d)\D(\d\d)')
_FRAGMENT = 'event_'
# In minutes
_UTC_OFFSETS = range(-12 * 60, 14 * 60 + 1, 15)


def build_event_address(moodle_url: MoodleURL, start: int, event_id: int | None) -> str:
    fragment = '' if event_id is None else f'#{_FRAGMENT}{event_id}'
    return f'{moodle_url.url_for_links}calendar/view.php?view=day&time={start}{fragment}'


def parse_start_minute(event: File) -> int | None:
    "@return: Minutes since 1970 in UTC, None for an entry of an older version"
    return _parse_address(str(event.content_fileurl))[0]


def parse_event_id(event: File) -> int | None:
    return _parse_address(str(event.content_fileurl))[1]


@lru_cache(maxsize=10_000)
def _parse_address(address: str) -> tuple[int | None, int | None]:
    try:
        parts = urlsplit(address)
        start_minute = int(parse_qs(parts.query)['time'][0]) // 60
    except (KeyError, ValueError):
        return None, None
    event_id = parts.fragment.removeprefix(_FRAGMENT)
    return start_minute, int(event_id) if event_id.isdecimal() else None


def name_as_today(event: File) -> str:
    return _cut_as_today(str(event.content_filename))


@lru_cache(maxsize=10_000)
def _cut_as_today(name: str) -> str:
    "Older versions cut long names later."
    return NAMING_IN_LISTS.truncate(name, is_file=False)


def name_without_time(event: File) -> str:
    return _LOCAL_TIME_IN_NAME.sub('', name_as_today(event), count=1)


def find_starts(
    listed: Mapping[int, list[File]], saved: Mapping[int, list[File]], pages: EventPages
) -> dict[File, int]:
    """
    @param listed: What Moodle lists now, by the id of the course
    @param saved: What the archive has, by the id of the course
    @return: The start of each saved event in minutes. An older entry that belongs to no listed event is left out.
    """
    starts = {}
    candidates = []
    for course_id, events in listed.items():
        entries = saved.get(course_id, [])
        starts.update({entry: start for entry in entries if (start := parse_start_minute(entry)) is not None})
        candidates += _find_candidates(events, entries)

    unchanged_of_month: dict[str, list[_Candidate]] = defaultdict(list)
    for candidate in candidates:
        if candidate.is_unchanged(pages):
            unchanged_of_month[candidate.month].append(candidate)
    is_from_this_time_zone = True
    # Two time zones can have the same time in winter and not in summer.
    for unchanged_events in unchanged_of_month.values():
        clocks = _find_clocks(unchanged_events)
        is_from_this_time_zone &= clocks == [0]
        starts.update(_match_unchanged_events(unchanged_events, clocks))
    if is_from_this_time_zone:
        # An edited event has the same name as before.
        for entry, event, minutes_ahead in candidates:
            if minutes_ahead == 0:
                starts.setdefault(entry, parse_start_minute(event))
    return starts


class _Candidate(NamedTuple):
    "A listed event that an older entry can stand for"

    entry: File
    event: File
    # Of the clock here, for the clock of the computer that saved the entry
    minutes_ahead: int

    @property
    def month(self) -> str:
        return str(self.event.content_filename)[:7]

    def is_unchanged(self, pages: EventPages) -> bool:
        # An event of another hour that was changed in the same second looks like one of another time zone.
        return self.event.content_timemodified == self.entry.content_timemodified and not pages.have_different_words(
            self.event, self.entry
        )


def _find_clocks(unchanged_events: list[_Candidate]) -> list[int]:
    "@return: How many minutes ahead the clocks were that can have saved the entries, the most probable first"
    entries, events = defaultdict(set), defaultdict(set)
    for entry, event, minutes_ahead in unchanged_events:
        entries[minutes_ahead].add(entry)
        events[minutes_ahead].add(event)
    # Each entry explains one event. Most archives never see another time zone, so this one wins a tie.
    clocks = sorted(entries, key=lambda clock: (-min(len(entries[clock]), len(events[clock])), clock != 0))
    return [0] if clocks[0] == 0 else clocks


def _match_unchanged_events(unchanged_events: list[_Candidate], clocks: list[int]) -> dict[File, int]:
    starts = {}
    explained_events = set()
    for clock in clocks:
        for entry, event, minutes_ahead in unchanged_events:
            if minutes_ahead == clock and entry not in starts and event not in explained_events:
                starts[entry] = parse_start_minute(event)
                explained_events.add(event)
    return starts


def _find_candidates(listed: list[File], saved: list[File]) -> Iterator[_Candidate]:
    known_ids = {parse_event_id(entry) for entry in saved} - {None}
    events_of_name = defaultdict(list)
    for event in listed:
        local_minute = _parse_local_minute(event)
        if local_minute is not None and parse_event_id(event) not in known_ids:
            events_of_name[name_without_time(event)].append((event, local_minute, parse_start_minute(event)))
    for entry in saved:
        saved_minute = _parse_local_minute(entry)
        if saved_minute is None or parse_start_minute(entry) is not None:
            continue
        for event, local_minute, start in events_of_name.get(name_without_time(entry), []):
            if saved_minute == local_minute or saved_minute - start in _UTC_OFFSETS:
                yield _Candidate(entry, event, saved_minute - local_minute)


def _parse_local_minute(event: File) -> int | None:
    "@return: The time in the name in minutes since 1970, as if it was UTC"
    local_time = _LOCAL_TIME_IN_NAME.match(str(event.content_filename))
    if local_time is None:
        return None
    try:
        return int(datetime(*map(int, local_time.groups()), tzinfo=UTC).timestamp()) // 60
    except ValueError:
        return None
