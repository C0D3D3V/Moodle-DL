"""
Several events of a course can have the same time and name. The comparison would take them for versions of one, and one
would replace the other. The same holds for events that got the same file name in two time zones.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Hashable
from functools import partial

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.event_pages import load_page_without_dates, load_words
from moodle_dl.moodle.event_starts import find_starts, name_as_today, name_without_time, parse_start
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
    starts = find_starts(listed_events, saved_events)

    missing_events = []
    for course in courses:
        saved = saved_events[course.id]
        uses_of_names = Counter(name_as_today(event) for event in saved)
        saved_of_event = _group(
            [event for event in saved if id(event) in starts],
            lambda event: (starts[id(event)], name_without_time(event)),
        )
        kept_ids = set()
        listed_of_event = _group(listed_events[course.id], lambda event: (parse_start(event), name_without_time(event)))
        for key, listed in listed_of_event.items():
            entries = saved_of_event.get(key, [])
            others, other_saved = _remove_saved(listed, entries)
            if not entries and uses_of_names[_name(listed[0])] == 0:
                # They are new, and nothing has their name.
                kept_ids.update(id(event) for event in others)
                continue
            if len(others) == len(other_saved) == 1:
                (event,), (saved_event,) = others, other_saved
                if name_as_today(saved_event) != _name(event):
                    event.content_filename = saved_event.content_filename
                is_name_unique = uses_of_names[name_as_today(event)] == 1 and not any(
                    _name(other) == _name(event) for other in listed_events[course.id] if other is not event
                )
                if is_name_unique:
                    # The comparison finds the entry.
                    kept_ids.add(id(event))
                    continue
                _make_new_version(event, saved_event)
            missing_events += [(course.id, event) for event in others]
        course.files = [file for file in course.files if not _is_event(file) or id(file) in kept_ids]
    if missing_events:
        database.store_pending_files(missing_events)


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


def _remove_saved(listed: list[File], saved: list[File]) -> tuple[list[File], list[File]]:
    """
    An archive that was used in two time zones can have an event under two names. Then only the copy with the name of
    this time zone gets new versions.
    @return: The listed events that no saved one explains, and the saved ones that can be older versions of them
    """
    with_same_name = [event for event in saved if name_as_today(event) == _name(listed[0])]
    with_other_name = [event for event in saved if name_as_today(event) != _name(listed[0])]
    others, other_saved = _remove_unchanged(listed, with_same_name)
    others, saved_elsewhere = _remove_unchanged(others, with_other_name)
    second_copies = {
        id(entry)
        for entry in [*other_saved, *saved_elsewhere]
        for event in listed
        if event.content_timemodified == entry.content_timemodified and load_words(event) == load_words(entry)
    }
    other_saved, saved_elsewhere = (
        [event for event in entries if id(event) not in second_copies] for entries in (other_saved, saved_elsewhere)
    )
    return others, other_saved or saved_elsewhere


def _make_new_version(event: File, saved_event: File) -> None:
    if saved_event.pending_id is not None:
        # The noted version did not arrive, so the new one takes its place.
        event.pending_id = saved_event.pending_id
        event.old_file = saved_event.old_file
    else:
        event.old_file = saved_event
    event.modified = event.old_file is not None


def _remove_unchanged(listed: list[File], saved: list[File]) -> tuple[list[File], list[File]]:
    "@return: The listed events that no saved one explains, and the saved ones that explain nothing"
    different_events = []
    if len(listed) > 1 or len(saved) > 1:
        # Older versions wrote the dates in the language of the system, so the size of their pages does not tell which
        # event it is.
        old_pages = [event for event in saved if parse_start(event) is None and load_words(event) is not None]
        others = [event for event in saved if event not in old_pages]
        if old_pages:
            for load in (load_page_without_dates, load_words):
                listed, old_pages = _remove_pairs(listed, old_pages, partial(_time_and_content, load))
        saved, different_events = others, old_pages
    listed, saved = _remove_pairs(listed, saved, lambda event: (event.content_timemodified, event.content_filesize))
    if len(listed) == len(saved):
        # The size also depends on the version. With another number, one can be a new event that was changed at the same
        # time.
        listed, saved = _remove_pairs(
            listed, saved, lambda event: event.content_timemodified, only_if_equally_many=True
        )
    return listed, saved + different_events


def _time_and_content(load: Callable[[File], str | None], event: File) -> tuple[int, str | None]:
    return event.content_timemodified, load(event)


def _remove_pairs(
    listed: list[File], saved: list[File], key_of: Callable[[File], Hashable], only_if_equally_many: bool = False
) -> tuple[list[File], list[File]]:
    "@return: The listed and the saved events that are left. Each saved event explains one listed event."
    listed_of_key, saved_of_key = _group(listed, key_of), _group(saved, key_of)
    left_listed, left_saved = [], []
    for key in {**listed_of_key, **saved_of_key}:
        events, entries = listed_of_key.get(key, []), saved_of_key.get(key, [])
        pairs = min(len(events), len(entries))
        if only_if_equally_many and len(events) != len(entries):
            pairs = 0
        left_listed += events[pairs:]
        left_saved += entries[pairs:]
    return left_listed, left_saved


def _group(events: list[File], key_of: Callable[[File], Hashable]) -> dict[Hashable, list[File]]:
    groups = defaultdict(list)
    for event in events:
        groups[key_of(event)].append(event)
    return groups


def _name(event: File) -> str:
    return str(event.content_filename)


def _is_event(file: File) -> bool:
    return file.module_modname == 'calendar' and file.content_type == 'html'
