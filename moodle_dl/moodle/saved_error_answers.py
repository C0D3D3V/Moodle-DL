"""Replaces error messages of Moodle that older versions saved under the name of a file."""

import copy
import logging
import os

from moodle_dl.database import StateRecorder
from moodle_dl.file_comparison import files_have_same_path
from moodle_dl.moodle.error_answers import load_saved_error_answer
from moodle_dl.moodle.pluginfile import find_copied_file
from moodle_dl.types import Course, File


def add_files_with_saved_error(changes: list[Course], courses: list[Course], database: StateRecorder) -> list[Course]:
    """
    The archive is searched only once, because this version saves no error messages.
    @param courses: What Moodle lists now
    @return: The changes with the files whose saved content is an error message. It becomes their old version.
    """
    file_ids = database.get_ids_of_saved_error_answers()
    if file_ids is None:
        stored_courses = database.get_stored_files()
        entries = [file for course in stored_courses for file in course.files]
        file_ids = {entry.file_id for entry in entries if _has_error_instead_of_file(entry)}
        # The download folder can be on a drive that is not connected.
        if any(os.path.isfile(entry.saved_to) for entry in entries):
            database.store_ids_of_saved_error_answers(file_ids)
    elif file_ids:
        stored_courses = database.get_stored_files()

    if not file_ids:
        return changes

    count = 0
    course_of = {course.id: course for course in courses}
    change_of = {course.id: course for course in changes}
    for stored_course in stored_courses:
        course = course_of.get(stored_course.id)
        # The student can have replaced the message with the file.
        entries = [
            entry
            for entry in stored_course.files
            if entry.file_id in file_ids and (not os.path.isfile(entry.saved_to) or _is_error_answer(entry.saved_to))
        ]
        if course is None or not entries:
            continue
        change = change_of.get(course.id)
        if change is None:
            change = Course(course.id, course.fullname)
            changes.append(change)
        count += _add_files(change, course, entries)
        if not change.files:
            changes.remove(change)

    if count > 0:
        logging.info('%d saved files hold an error message of Moodle and are downloaded again', count)
    return changes


def _add_files(change: Course, course: Course, entries: list[File]) -> int:
    "@return: The number of entries that will be downloaded again"
    count = 0
    known_changes = {file.old_file.file_id: file for file in change.files if file.old_file is not None}
    deleted_ids = {file.file_id for file in change.files if file.deleted}
    for entry in entries:
        if entry.file_id in deleted_ids:
            continue
        count += 1
        known_change = known_changes.get(entry.file_id)
        if known_change is not None:
            known_change.moved = False
            known_change.modified = True
            continue
        listed_file = _find_listed_file(course, entry)
        if listed_file is None:
            # For example the attachment of an old forum post, because Moodle lists only new posts
            listed_file = copy.copy(entry)
            listed_file.may_be_gone = True
        listed_file.modified = True
        listed_file.old_file = entry
        if listed_file not in change.files:
            change.files.append(listed_file)
    return count


def _find_listed_file(course: Course, entry: File) -> File | None:
    for file in course.files:
        if (
            file.old_file is None
            and files_have_same_path(file, entry)
            and find_copied_file(file) == find_copied_file(entry)
        ):
            return file
    return None


def _has_error_instead_of_file(entry: File) -> bool:
    if find_copied_file(entry) is None:
        return False
    try:
        size = os.path.getsize(entry.saved_to)
    except (OSError, ValueError):
        return False
    listed_size = entry.content_filesize
    if isinstance(listed_size, int) and listed_size > 0:
        return size != listed_size and _is_error_answer(entry.saved_to)
    # Without a size, nothing tells a real JSON file with the same text from an error message.
    return not entry.content_filename.lower().endswith('.json') and _is_error_answer(entry.saved_to)


def _is_error_answer(path: str) -> bool:
    try:
        return load_saved_error_answer(path) is not None
    except (OSError, ValueError):
        return False
