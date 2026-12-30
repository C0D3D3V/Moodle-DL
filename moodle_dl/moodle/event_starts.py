"""
When the events of the calendar start. The file name of an event holds its local time, so it depends on the time zone of
the computer that saved it. The start does not, and it is part of the address of an event.

Entries of older versions have no address. Their time zone is found with the events that Moodle lists with the same name
and the same time of change.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from functools import lru_cache
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

from moodle_dl.file_naming import NAMING_IN_LISTS
from moodle_dl.moodle.event_pages import have_different_words, load_words
from moodle_dl.types import File, MoodleURL

_LOCAL_TIME_IN_NAME = re.compile(r'(\d{4})\.(\d\d)\.(\d\d)\D(\d\d)\D(\d\d)')
_SAME_NAME = 'same name'
# In minutes
_SMALLEST_UTC_OFFSET = -12 * 60
_LARGEST_UTC_OFFSET = 14 * 60
_UNIT_OF_UTC_OFFSETS = 15
_SUMMER_TIME = 60


def build_event_address(moodle_url: MoodleURL, start: int, event_id: int | None) -> str:
    fragment = '' if event_id is None else f'#event_{event_id}'
    return f'{moodle_url.url_for_links}calendar/view.php?view=day&time={start}{fragment}'


def parse_start(event: File) -> int | None:
    "@return: Unix seconds, None for an entry of an older version"
    return _parse_time_in_address(str(event.content_fileurl))


@lru_cache(maxsize=10_000)
def _parse_time_in_address(address: str) -> int | None:
    try:
        return int(parse_qs(urlsplit(address).query)['time'][0])
    except (KeyError, ValueError):
        return None


def name_as_today(event: File) -> str:
    return _cut_as_today(str(event.content_filename))


@lru_cache(maxsize=10_000)
def _cut_as_today(name: str) -> str:
    "Older versions cut long names later."
    return NAMING_IN_LISTS.truncate(name, is_file=False)


def name_without_time(event: File) -> str:
    return _LOCAL_TIME_IN_NAME.sub('', name_as_today(event), count=1)


def find_starts(listed: Mapping[int, list[File]], saved: Mapping[int, list[File]]) -> dict[int, int]:
    """
    @param listed: What Moodle lists now, by the id of the course
    @param saved: What the archive has, by the id of the course
    @return: The start of each saved event by its id(). An older entry that belongs to no listed event is left out.
    """
    courses = [_EventsOfCourse(events, saved.get(course_id, [])) for course_id, events in listed.items()]
    votes = Counter()
    for course in courses:
        votes.update(course.find_offsets_of_unchanged_events())
    # Most archives never see another time zone, so the same name wins a tie. sorted() keeps the order of equal ones.
    offsets = sorted({_SAME_NAME: 0, **votes}, key=lambda offset: -votes[offset])

    starts = {}
    for course in courses:
        course.match_unchanged_events(offsets)
        # Without an unchanged event as evidence, the entries are from this time zone.
        course.match_edited_events([offset for offset in offsets if votes[offset] > 0] or [_SAME_NAME])
        starts.update(course.starts)
    return starts


class _Candidate(NamedTuple):
    "A listed event that an older entry can stand for"

    event: File
    # Minutes that the clock was ahead of UTC if the entry is this event, None if its name holds no time
    utc_offset: int | None
    has_same_name: bool
    is_unchanged: bool

    @property
    def offset(self) -> int | str:
        return _SAME_NAME if self.has_same_name else self.utc_offset


class _EventsOfCourse:
    def __init__(self, listed: list[File], saved: list[File]):
        self.starts: dict[int, int] = {}
        self._explained_events: set[int] = set()
        self._saved_name_of: dict[tuple[str, int], str] = {}

        listed_of_name: dict[str, list[File]] = defaultdict(list)
        for event in listed:
            if parse_start(event) is not None:
                listed_of_name[name_without_time(event)].append(event)
        old_entries = []
        for entry in saved:
            if parse_start(entry) is None:
                old_entries.append(entry)
            else:
                self._add_entry_with_start(entry, listed_of_name[name_without_time(entry)])
        self._candidates_of = [
            (entry, list(_find_candidates(entry, listed_of_name[name_without_time(entry)]))) for entry in old_entries
        ]

    def _add_entry_with_start(self, entry: File, listed: list[File]) -> None:
        unchanged_events = [
            event
            for event in listed
            if event.content_timemodified == entry.content_timemodified
            and parse_start(event) == parse_start(entry)
            and id(event) not in self._explained_events
        ]
        # Two events can have the same start, name and time of change. Then the id in the address tells them apart.
        unchanged_events.sort(key=lambda event: event.content_fileurl != entry.content_fileurl)
        self._assign(entry, parse_start(entry), next(iter(unchanged_events), None))

    def find_offsets_of_unchanged_events(self) -> list[int | str]:
        return [
            candidate.offset
            for entry, candidates in self._candidates_of
            for candidate in candidates
            if candidate.is_unchanged
            and id(candidate.event) not in self._explained_events
            # An event of another hour that was changed in the same second looks like one of another time zone.
            and (candidate.offset == _SAME_NAME or not have_different_words(candidate.event, entry))
        ]

    def match_unchanged_events(self, offsets: list[int | str]) -> None:
        for offset in offsets:
            # In another time zone, the same name can belong to an event of another hour.
            can_trust_name = offset == offsets[0] == _SAME_NAME
            for entry, candidates in self._candidates_of:
                if id(entry) in self.starts:
                    continue
                for candidate in candidates:
                    event = candidate.event
                    if (
                        candidate.is_unchanged
                        and candidate.offset == offset
                        and id(event) not in self._explained_events
                        and (can_trust_name or not have_different_words(event, entry))
                    ):
                        self._assign(entry, parse_start(event), event)
                        break

    def match_edited_events(self, offsets: list[int | str]) -> None:
        for offset in offsets:
            self._match_edited_events(lambda candidate, offset=offset: candidate.offset == offset)
        # The unchanged events can all be from winter and the edited one from summer.
        offsets_in_other_season = {
            offset + change for offset in offsets if offset != _SAME_NAME for change in (-_SUMMER_TIME, _SUMMER_TIME)
        }
        self._match_edited_events(lambda candidate: candidate.utc_offset in offsets_in_other_season, is_guess=True)

    def _match_edited_events(self, has_offset: Callable[[_Candidate], bool], is_guess: bool = False) -> None:
        for entry, candidates in self._candidates_of:
            if id(entry) in self.starts or (is_guess and _is_second_copy(entry, candidates)):
                continue
            events = [
                candidate.event
                for candidate in candidates
                if has_offset(candidate) and self._can_be_edited(candidate.event, entry)
            ]
            if events and not (is_guess and len({parse_start(event) for event in events}) > 1):
                event = min(events, key=lambda event: id(event) in self._explained_events)
                self._assign(entry, parse_start(event), None)

    def _can_be_edited(self, event: File, entry: File) -> bool:
        name = name_as_today(entry)
        saved_name = self._saved_name_of.get((name_without_time(event), parse_start(event)), name)
        return id(event) not in self._explained_events or saved_name == name

    def _assign(self, entry: File, start: int, unchanged_event: File | None) -> None:
        self.starts[id(entry)] = start
        self._saved_name_of.setdefault((name_without_time(entry), start), name_as_today(entry))
        if unchanged_event is not None:
            self._explained_events.add(id(unchanged_event))


def _find_candidates(entry: File, listed: list[File]) -> Iterator[_Candidate]:
    "@param listed: Events with the same name, apart from the time in it"
    name = name_as_today(entry)
    local_minute = _parse_local_minute(entry)
    for event in listed:
        has_same_name = name_as_today(event) == name
        utc_offset = None if local_minute is None else local_minute - parse_start(event) // 60
        if has_same_name or (utc_offset is not None and _is_possible(utc_offset)):
            is_unchanged = event.content_timemodified == entry.content_timemodified
            yield _Candidate(event, utc_offset, has_same_name, is_unchanged)


def _is_second_copy(entry: File, candidates: list[_Candidate]) -> bool:
    "Whether the archive has the event under two names, because it was used in two time zones"
    return any(candidate.is_unchanged and load_words(candidate.event) == load_words(entry) for candidate in candidates)


def _is_possible(utc_offset: int) -> bool:
    return _SMALLEST_UTC_OFFSET <= utc_offset <= _LARGEST_UTC_OFFSET and utc_offset % _UNIT_OF_UTC_OFFSETS == 0


def _parse_local_minute(entry: File) -> int | None:
    "@return: The time in the name in minutes since 1970, as if it was UTC"
    local_time = _LOCAL_TIME_IN_NAME.match(str(entry.content_filename))
    if local_time is None:
        return None
    try:
        return int(datetime(*map(int, local_time.groups()), tzinfo=UTC).timestamp()) // 60
    except ValueError:
        return None
