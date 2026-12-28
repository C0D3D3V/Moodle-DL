"""
A full sync reads everything again that a sync normally reads only after a change. The archive can have it under another
name, so this step comes before the comparison.
"""

import re
from collections import Counter

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.pluginfile import parse_pluginfile_url
from moodle_dl.types import Course, File

# The name of a saved post begins with "[<post id>]". Restricted file names have no brackets, some only the number.
_ID_OF_SAVED_POST = re.compile(r'\[?([0-9]+)(?:[\]_]|$)')


def match_with_archive(courses: list[Course], database: StateRecorder) -> None:
    """
    Change what Moodle lists, so that the comparison finds the entry of each saved post, attachment and event. A post
    keeps the folder and the name it has in the archive.
    @param courses: What Moodle lists now. Files that must not be compared are removed.
    """
    stored_files = {course.id: course.files for course in database.get_stored_files()}
    deleted_files = {course.id: course.files for course in database.get_deleted_forum_and_calendar_files_on_disk()}
    pending_files: dict[int, list[File]] = {}
    for pending in database.get_pending_files():
        pending_files.setdefault(pending.course_id, []).append(pending.file)

    missing_events = []
    for course in courses:
        saved_files = stored_files.get(course.id, [])
        _remove_files_of_course_that_was_away(course, deleted_files.get(course.id, []))
        _use_places_of_saved_posts(course, saved_files)
        events = _take_missing_events(course, [*saved_files, *pending_files.get(course.id, [])])
        missing_events += [(course.id, event) for event in events]
    if missing_events:
        database.store_pending_files(missing_events)


def _remove_files_of_course_that_was_away(course: Course, deleted_files: list[File]) -> None:
    "Its entries count as deleted, but the student still has the files."
    keys_of_kept_files = {_key(file) for file in deleted_files} - {None}
    course.files = [file for file in course.files if _key(file) not in keys_of_kept_files]


def _use_places_of_saved_posts(course: Course, saved_files: list[File]) -> None:
    # Archives can have several copies of a post. The last one is the newest.
    entry_of_key = {_key_of_post(entry): entry for entry in saved_files}
    for file in course.files:
        key = _key_of_post(file)
        entry = entry_of_key.get(key) if key is not None else None
        if entry is None:
            continue
        file.module_id = entry.module_id
        file.module_name = entry.module_name
        file.section_name = entry.section_name
        file.content_filepath = entry.content_filepath
        file.content_filename = entry.content_filename
        if file.content_type == 'description' and entry.hash in (None, file.hash):
            # The same text. Moodle before 3.7 sends the time of the last change, later versions that of the creation.
            file.hash = entry.hash
            file.content_timemodified = entry.content_timemodified


def _take_missing_events(course: Course, saved_files: list[File]) -> list[File]:
    """
    Several events can have the same time and name, and the comparison would take them for versions of one.
    @return: Those that the archive lacks beside a saved one with the same name
    """
    saved_events = Counter(key for file in saved_files if (key := _key_of_event(file)) is not None)
    names_of_unchanged_events = set()
    other_files = []
    for file in course.files:
        key = _key_of_event(file)
        if key is not None and saved_events[key] > 0:
            saved_events[key] -= 1
            names_of_unchanged_events.add(file.content_filename)
        else:
            other_files.append(file)

    missing_events = [
        file
        for file in other_files
        if _key_of_event(file) is not None and file.content_filename in names_of_unchanged_events
    ]
    missing_ids = {id(event) for event in missing_events}
    course.files = [file for file in other_files if id(file) not in missing_ids]
    return missing_events


def _key(file: File) -> tuple | None:
    return _key_of_post(file) or _key_of_event(file)


def _key_of_post(file: File) -> tuple | None:
    "@return: What identifies the text or an attachment of a post, None for everything else"
    if file.module_modname != 'forum':
        return None
    if file.content_type == 'forum_file':
        moodle_file = parse_pluginfile_url(file.content_fileurl)
        return ('attachment', moodle_file.path) if moodle_file is not None else None
    # The placeholder that Moodle sends for a hidden post has no time, neither has the intro of the forum.
    if file.content_type == 'description' and file.content_timemodified != 0:
        match = _ID_OF_SAVED_POST.match(file.content_filename)
        return ('post', int(match[1])) if match is not None else None
    return None


def _key_of_event(file: File) -> tuple | None:
    if file.module_modname != 'calendar' or file.content_type != 'html':
        return None
    return ('event', file.content_filename, file.content_filesize, file.content_timemodified)
