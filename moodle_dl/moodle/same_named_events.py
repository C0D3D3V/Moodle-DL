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
    Remove the events that the archive has from what Moodle lists. If one of the others can not be a new version for
    sure, it is removed too and noted as missing, see pending_files.py. Nothing can replace it or be replaced by it.
    @param courses: What Moodle lists now
    """
    if not any(_is_event(file) for course in courses for file in course.files):
        return
    saved_events = defaultdict(list)
    for course in database.get_stored_files():
        saved_events[course.id] += [file for file in course.files if _is_event(file)]
    for pending in database.get_pending_files():
        if _is_event(pending.file):
            saved_events[pending.course_id].append(pending.file)

    missing_events = []
    for course in courses:
        listed_of_name = _group([file for file in course.files if _is_event(file)], _name)
        saved_of_name = _group(saved_events[course.id], _name)
        kept_ids = set()
        for name, listed in listed_of_name.items():
            saved = saved_of_name.get(name, [])
            others = _remove_unchanged(listed, saved)
            if not saved or len(saved) == len(listed) == 1:
                # They are new, or the only event with this name was edited.
                kept_ids.update(id(event) for event in others)
            else:
                missing_events += [(course.id, event) for event in others]
        course.files = [file for file in course.files if not _is_event(file) or id(file) in kept_ids]
    if missing_events:
        database.store_pending_files(missing_events)


def _remove_unchanged(listed: list[File], saved: list[File]) -> list[File]:
    "@return: The listed events that no saved one explains"
    listed, saved = _remove_pairs(listed, saved, lambda event: (event.content_timemodified, event.content_filesize))
    # The size is that of the page that Moodle-DL writes, which depends on the version and the language of the system.
    listed, _ = _remove_pairs(listed, saved, lambda event: event.content_timemodified, only_if_equally_many=True)
    return listed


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
