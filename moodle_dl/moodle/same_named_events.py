"""
Several events of a course can have the same time and name, or got the same file name in two time zones. The comparison
would take them for versions of one, and one would replace the other.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Hashable

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.event_addresses import parse_event_address
from moodle_dl.types import Course, File

_LENGTH_OF_LOCAL_TIME = len('2024.01.31 10_00')


def separate_same_named_events(courses: list[Course], database: StateRecorder) -> None:
    """
    Remove the events that the archive has from what Moodle lists. The others are removed too and noted as missing, see
    pending_files.py, if the comparison could take them for a version of the wrong event. An edited event gets the file
    name that it has in the archive, which can come from another time zone.
    @param courses: What Moodle lists now
    """
    if not any(_is_event(file) for course in courses for file in course.files):
        return
    saved_events = _load_saved_events(database)
    missing_events = []
    for course in courses:
        kept, missing = _separate([file for file in course.files if _is_event(file)], saved_events[course.id])
        kept_ids = {id(event) for event in kept}
        course.files = [file for file in course.files if not _is_event(file) or id(file) in kept_ids]
        missing_events += [(course.id, event) for event in missing]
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


def _separate(listed_events: list[File], saved_events: list[File]) -> tuple[list[File], list[File]]:
    "@return: The new and edited events that the comparison takes for the right ones, and the other new and edited ones"
    saved_of_key = _group(saved_events, _key)
    uses_of_names = Counter(_name(event) for event in saved_events)
    kept, missing = [], []
    for name, listed in _group(listed_events, _name).items():
        keys = dict.fromkeys([name, *map(_key, listed)])
        saved = [event for key in keys for event in saved_of_key.get(key, [])]
        new, edited = _find_changes(name, listed, saved)
        for event, saved_event in edited:
            if len(listed) == uses_of_names[name] == 1 and _name(saved_event) == name:
                kept.append(event)
            else:
                _make_new_version(event, saved_event)
                missing.append(event)
        if uses_of_names[name] == 0:
            kept += new
        else:
            missing += new
    return kept, missing


def _find_changes(name: str, listed: list[File], saved: list[File]) -> tuple[list[File], list[tuple[File, File]]]:
    """
    @param name: The file name of the listed events
    @param saved: Those with this file name, and those with the same start and title from another time zone
    @return: The new events, and the edited ones with the saved event that each of them replaces
    """
    saved_at = {address: event for event in saved if (address := parse_event_address(event)) is not None}
    pairs = [(event, saved_at.get(parse_event_address(event))) for event in listed]
    edited = [
        (event, saved_event)
        for event, saved_event in pairs
        if saved_event is not None and saved_event.content_timemodified != event.content_timemodified
    ]
    unknown = [event for event, saved_event in pairs if saved_event is None]
    known_from_other_zone = [event for event, saved_event in pairs if saved_event and _name(saved_event) != name]

    found_ids = {id(saved_event) for _, saved_event in pairs}
    gone = [event for event in saved if _name(event) == name and id(event) not in found_ids]
    # The known ones come first, because each can have an entry of an older version too. That one explains no new event.
    others, gone = _remove_unchanged(known_from_other_zone + unknown, gone)
    new = [event for event in others if event not in known_from_other_zone]
    is_only_change = new and not edited and len(others) == len(gone) == 1
    # Events with other ids from the same second were imported together, so they are not versions of one.
    if is_only_change and new[0].content_timemodified != gone[0].content_timemodified:
        return [], [(new[0], gone[0])]
    return new, edited


def _make_new_version(event: File, saved_event: File) -> None:
    event.content_filename = saved_event.content_filename
    if saved_event.pending_id is not None:
        # The noted version did not arrive, so the new one takes its place.
        event.pending_id = saved_event.pending_id
        event.old_file = saved_event.old_file
    else:
        event.old_file = saved_event
    event.modified = event.old_file is not None


def _remove_unchanged(listed: list[File], saved: list[File]) -> tuple[list[File], list[File]]:
    """
    @return: The listed events that no entry of an older version explains, and the saved ones that explain nothing. An
        entry with an address explains only the event with its id.
    """
    with_address = [event for event in saved if parse_event_address(event) is not None]
    older = [event for event in saved if parse_event_address(event) is None]
    listed, older = _remove_pairs(listed, older, lambda event: (event.content_timemodified, event.content_filesize))
    if len(listed) == len(older) + len(with_address):
        # The size is that of the page that Moodle-DL writes, which depends on the version and the language of the
        # system. With another number, one can be a new event that was changed at the same time.
        listed, older = _remove_pairs(
            listed, older, lambda event: event.content_timemodified, only_if_equally_many=True
        )
    return listed, older + with_address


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


def _key(event: File) -> Hashable:
    "What an event has in common with those that it could be mistaken for: the start and the title, or the file name"
    address = parse_event_address(event)
    return _name(event) if address is None else (address[0], _name(event)[_LENGTH_OF_LOCAL_TIME:])


def _name(event: File) -> str:
    return str(event.content_filename)


def _is_event(file: File) -> bool:
    return file.module_modname == 'calendar' and file.content_type == 'html'
