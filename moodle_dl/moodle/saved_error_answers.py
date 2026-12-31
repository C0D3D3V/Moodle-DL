"""Replaces error messages of Moodle that older versions saved under the name of a file."""

import copy
import logging
import os

from moodle_dl.database import SavedErrorAnswer, StateRecorder
from moodle_dl.file_comparison import files_have_same_path
from moodle_dl.moodle.error_answers import is_saved_error_answer
from moodle_dl.moodle.moved_addresses import MovedAddresses
from moodle_dl.moodle.pluginfile import build_download_url, find_copied_file
from moodle_dl.types import Course, File, MoodleURL
from moodle_dl.utils import PathTools as PT


def add_files_with_saved_error(
    changes: list[Course],
    courses: list[Course],
    database: StateRecorder,
    moodle_url: MoodleURL,
    moved_addresses: MovedAddresses,
) -> list[Course]:
    """
    @param courses: What Moodle lists now
    @return: The changes with the files whose saved content is an error message. It becomes their old version.
    """
    entries_of_courses = _find_entries_with_error(database)
    course_of = {course.id: course for course in courses}
    change_of = {course.id: course for course in changes}
    count = 0
    for course_id, entries in entries_of_courses.items():
        course = course_of.get(course_id)
        if course is None:
            continue
        change = change_of.get(course_id) or Course(course.id, course.fullname, naming=course.naming)
        count += _add_files(change, course, _chain_entries_of_same_file(entries), moodle_url, moved_addresses)
        if change.files and course_id not in change_of:
            changes.append(change)

    if count > 0:
        logging.info('%d saved files hold an error message of Moodle and are downloaded again', count)
    return changes


def has_error_instead_of_file(entry: File) -> bool:
    if find_copied_file(entry) is None:
        return False
    try:
        size = os.path.getsize(entry.saved_to)
    except (OSError, ValueError):
        return False
    listed_size = entry.content_filesize
    if isinstance(listed_size, int) and listed_size > 0:
        return size != listed_size and is_saved_error_answer(entry.saved_to)
    # Without a size, nothing tells a real JSON file with the same text from an error message.
    return not entry.content_filename.lower().endswith('.json') and is_saved_error_answer(entry.saved_to)


def _find_entries_with_error(database: StateRecorder) -> dict[int, list[File]]:
    "@return: The entries by the id of their course. The archive is searched once, as this version saves no messages."
    known_errors = database.get_saved_error_answers()
    if known_errors == {}:
        return {}
    entries_of_courses = {course.id: course.files for course in database.get_stored_files()}
    if known_errors is None:
        entries_on_disk = [
            entry for entries in entries_of_courses.values() for entry in entries if os.path.isfile(entry.saved_to)
        ]
        known_errors = {
            entry.file_id: SavedErrorAnswer() for entry in entries_on_disk if has_error_instead_of_file(entry)
        }
        # Without any file, the drive with the download folder may not be connected.
        if entries_on_disk:
            database.store_saved_error_answers(known_errors)
    all_entries = [entry for entries in entries_of_courses.values() for entry in entries]
    paths_of_unfinished_repairs = {
        PT.absolute_path(entry.saved_to)
        for entry in all_entries
        if entry.file_id in known_errors and known_errors[entry.file_id].is_being_replaced
    }
    paths_of_other_files = {
        PT.absolute_path(entry.saved_to) for entry in all_entries if entry.file_id not in known_errors
    }

    entries_with_error = {}
    for course_id, entries in entries_of_courses.items():
        for entry in entries:
            if entry.file_id not in known_errors:
                continue
            path = PT.absolute_path(entry.saved_to)
            entry.is_other_file_at_path = path in paths_of_other_files
            if (
                entry.is_other_file_at_path
                or path in paths_of_unfinished_repairs
                or not _was_replaced_by_student(entry.saved_to)
            ):
                entry.waits_for_moodle = known_errors[entry.file_id].waits
                entries_with_error.setdefault(course_id, []).append(entry)
    return entries_with_error


def _was_replaced_by_student(path: str) -> bool:
    return os.path.isfile(path) and not is_saved_error_answer(path)


def _chain_entries_of_same_file(entries: list[File]) -> list[File]:
    "Older versions could store a file several times with one path. The others become old versions of the first entry."
    last_entry_of: dict[tuple, File] = {}
    first_entries = []
    for entry in entries:
        key = (PT.absolute_path(entry.saved_to), find_copied_file(entry))
        if key in last_entry_of:
            last_entry_of[key].old_file = entry
        else:
            first_entries.append(entry)
        last_entry_of[key] = entry
    return first_entries


def _add_files(
    change: Course, course: Course, entries: list[File], moodle_url: MoodleURL, moved_addresses: MovedAddresses
) -> int:
    "@return: The number of entries that will be downloaded again"
    count = 0
    known_changes = {file.old_file.file_id: file for file in change.files if file.old_file is not None}
    deleted_ids = {file.file_id for file in change.files if file.deleted}
    for entry in entries:
        if entry.file_id in deleted_ids:
            continue
        file = known_changes.get(entry.file_id) or _find_listed_file(course, entry)
        if file is None and entry.waits_for_moodle:
            continue
        if file is None:
            # The token must not reach the site that was configured when the file was saved.
            download_url = build_download_url(moodle_url, moved_addresses.current_address_of(entry.content_fileurl))
            if download_url is None:
                continue
            # For example the attachment of an old forum post, because Moodle lists only new posts
            file = copy.copy(entry)
            file.content_fileurl = download_url
            file.may_be_gone = True
        count += 1
        file.moved = False
        file.modified = True
        file.replaces_error_answer = True
        file.old_file = entry
        if file not in change.files:
            change.files.append(file)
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
