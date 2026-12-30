"""
Several events of a course can have the same time and name. The comparison would take them for versions of one, and one
would replace the other. The same holds for events that got the same file name in two time zones.
"""

import logging
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.event_addresses import name_as_today, name_on_this_computer, parse_event_id
from moodle_dl.moodle.event_pages import EventPages
from moodle_dl.types import Course, File


def separate_same_named_events(courses: list[Course], database: StateRecorder) -> None:
    """
    Remove the events that the archive has from what Moodle lists. The others are removed too and noted as missing, see
    pending_files.py, if the comparison could take them for a version of the wrong event. An edited event gets the file
    name that it has in the archive, which can come from another time zone.
    @param courses: What Moodle lists now
    """
    listed_events = {course.id: [file for file in course.files if _is_event(file)] for course in courses}
    if not any(listed_events.values()):
        return
    saved_events = _load_saved_events(database)
    pages = EventPages()

    missing_events = []
    recognised_events = []
    for course in courses:
        saved_of_name = _group(saved_events[course.id], name_on_this_computer)
        uses_of_names = Counter(name_as_today(entry) for entry in saved_events[course.id])
        listed_names = Counter(name_as_today(event) for event in listed_events[course.id])
        kept_events = set()
        for name, listed in _group(listed_events[course.id], name_on_this_computer).items():
            saved = saved_of_name.get(name, [])
            recognised_events += _take_unchanged(listed, saved, pages)
            edited = _take_pairs(listed, saved, lambda event: parse_event_id(event) or event)
            if len(listed) == len(saved) == 1 and name_as_today(listed[0]) == name_as_today(saved[0]):
                edited.append((listed.pop(), saved.pop()))
            for event, entry in edited:
                file_name = name_as_today(event)
                if file_name == name_as_today(entry) and uses_of_names[file_name] == listed_names[file_name] == 1:
                    # The comparison finds the entry by its name.
                    kept_events.add(event)
                else:
                    _make_new_version(event, entry)
                    missing_events.append((course.id, event))
            for event in listed:
                if uses_of_names[name_as_today(event)] == 0:
                    kept_events.add(event)
                else:
                    missing_events.append((course.id, event))
        course.files = [file for file in course.files if not _is_event(file) or file in kept_events]
    _store_missing_addresses(recognised_events, database)
    if missing_events:
        database.store_pending_files(missing_events)


def _store_missing_addresses(recognised_events: list[tuple[File, File]], database: StateRecorder) -> None:
    "From now on, another time zone changes nothing for these entries of older versions."
    addresses = [
        (entry, event.content_fileurl)
        for event, entry in recognised_events
        if not entry.content_fileurl and entry.file_id is not None
    ]
    if not addresses:
        return
    try:
        database.store_addresses_of_events(addresses)
    except sqlite3.OperationalError as err:
        # Another program can hold the database. The next run finds the events again.
        logging.warning('Could not note the addresses of %d saved events: %s', len(addresses), err)


def _load_saved_events(database: StateRecorder) -> dict[int, list[File]]:
    saved_events = defaultdict(list)
    for pending in database.get_pending_files():
        if _is_event(pending.file):
            saved_events[pending.course_id].append(pending.file)
    # A noted new version stands for the entry that it replaces.
    replaced_ids = {event.old_file.file_id for events in saved_events.values() for event in events if event.old_file}
    for course in database.get_stored_files():
        saved_events[course.id] += [
            file for file in course.files if _is_event(file) and file.file_id not in replaced_ids
        ]
    return saved_events


def _make_new_version(event: File, entry: File) -> None:
    if name_as_today(event) != name_as_today(entry):
        event.content_filename = entry.content_filename
    if entry.pending_id is not None:
        # The noted version did not arrive, so the new one takes its place.
        event.pending_id = entry.pending_id
        event.old_file = entry.old_file
    else:
        event.old_file = entry
    event.modified = event.old_file is not None


def _take_unchanged(listed: list[File], saved: list[File], pages: EventPages) -> list[tuple[File, File]]:
    """
    Remove the listed events that a saved one explains, and the saved ones that explain one.
    @return: The pairs that are the same event without doubt, because their pages have the same words
    """
    _take_pairs(listed, saved, lambda event: (parse_event_id(event) or event, event.content_timemodified))
    pairs = _take_pairs_with_same_words(listed, saved, pages)

    # Without an id, the size and the time have to do.
    entries_without_id = [entry for entry in saved if parse_event_id(entry) is None]
    saved[:] = [entry for entry in saved if entry not in entries_without_id]
    _take_pairs(listed, entries_without_id, lambda event: (event.content_timemodified, event.content_filesize))
    if len(listed) == len(saved) + len(entries_without_id):
        # The size also depends on the version and the language of the system. With another number, one can be a new
        # event that was changed at the same time.
        _take_pairs(listed, entries_without_id, lambda event: event.content_timemodified, only_if_equally_many=True)
    saved += entries_without_id
    return pairs


def _take_pairs_with_same_words(listed: list[File], saved: list[File], pages: EventPages) -> list[tuple[File, File]]:
    pairs = []
    for load in (pages.load_without_dates, pages.load_words):
        pairs += _take_pairs(listed, saved, lambda event, load=load: (event.content_timemodified, load(event)))
    return pairs


def _take_pairs(
    listed: list[File], saved: list[File], key_of: Callable[[File], Hashable], only_if_equally_many: bool = False
) -> list[tuple[File, File]]:
    "Remove the pairs of a listed and a saved event with the same key from the lists, and return them."
    listed_of_key, saved_of_key = _group(listed, key_of), _group(saved, key_of)
    pairs = []
    for key, events in listed_of_key.items():
        entries = saved_of_key.get(key, [])
        if len(events) == len(entries) or not only_if_equally_many:
            pairs += zip(events, entries, strict=False)
    paired = {file for pair in pairs for file in pair}
    listed[:] = [event for event in listed if event not in paired]
    saved[:] = [entry for entry in saved if entry not in paired]
    return pairs


def _group(events: list[File], key_of: Callable[[File], Hashable]) -> dict[Hashable, list[File]]:
    groups = defaultdict(list)
    for event in events:
        groups[key_of(event)].append(event)
    return groups


def _is_event(file: File) -> bool:
    return file.module_modname == 'calendar' and file.content_type == 'html'
