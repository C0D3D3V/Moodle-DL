"""
Several events of a course can have the same time and name. The archive has no id of an event, so the comparison would
take them for versions of one, and one would replace the other.
"""

from collections import defaultdict
from collections.abc import Callable, Hashable

from moodle_dl.database import StateRecorder
from moodle_dl.types import Course, File


def separate_same_named_events(courses: list[Course], database: StateRecorder) -> None:
    """
    Remove the events that the archive has from what Moodle lists. The others are removed too and noted as missing, see
    pending_files.py, if the comparison could take them for a version of the wrong event.
    @param courses: What Moodle lists now
    """
    if not any(_is_event(file) for course in courses for file in course.files):
        return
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

    missing_events = []
    for course in courses:
        listed_of_name = _group([file for file in course.files if _is_event(file)], _name)
        saved_of_name = _group(saved_events[course.id], _name)
        kept_ids = set()
        for name, listed in listed_of_name.items():
            saved = saved_of_name.get(name, [])
            others, other_saved = _remove_unchanged(listed, saved)
            if not saved or len(saved) == len(listed) == 1:
                # They are new, or the only event with this name was edited.
                kept_ids.update(id(event) for event in others)
                continue
            if len(others) == len(other_saved) == 1:
                _make_new_version(others[0], other_saved[0])
            missing_events += [(course.id, event) for event in others]
        course.files = [file for file in course.files if not _is_event(file) or id(file) in kept_ids]
    if missing_events:
        database.store_pending_files(missing_events)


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
    listed, saved = _remove_pairs(listed, saved, lambda event: (event.content_timemodified, event.content_filesize))
    if len(listed) == len(saved):
        # The size is that of the page that Moodle-DL writes, which depends on the version and the language of the
        # system. With another number, one can be a new event that was changed at the same time.
        listed, saved = _remove_pairs(
            listed, saved, lambda event: event.content_timemodified, only_if_equally_many=True
        )
    return listed, saved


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
