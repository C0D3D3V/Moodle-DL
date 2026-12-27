"""
Files that Moodle lists only once and that did not arrive. The next run asks forums only for newer posts, so a file
whose download failed, was stopped or was never tried would otherwise be lost.
"""

import logging

from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.pluginfile import build_download_url, find_copied_file, parse_pluginfile_url
from moodle_dl.types import Course, File, MoodleURL


def add_pending_files(
    changes: list[Course],
    courses: list[Course],
    database: StateRecorder,
    config: ConfigHelper,
    moodle_url: MoodleURL,
) -> list[Course]:
    """
    @param changes: From StateRecorder.changes_of_new_version(), so its files are those of courses
    @param courses: What Moodle lists now
    @return: The changes with the files of earlier runs that did not arrive yet
    """
    course_of = {course.id: course for course in courses}
    pending_files = [pending for pending in database.get_pending_files() if pending.course_id in course_of]
    if not pending_files:
        return changes

    change_of = {course.id: course for course in changes}
    ids_of_changed_files = {id(file) for change in changes for file in change.files}
    listed_files = _ListedFiles(courses)
    # Files with the same name, for example two events, are told apart by their content first.
    listed_file_of = {
        pending.file.pending_id: listed_files.take(pending.course_id, pending.file, with_same_content=True)
        for pending in pending_files
    }
    skipped_files = 0
    for pending in pending_files:
        file = pending.file
        listed_file = listed_file_of[file.pending_id]
        # Two events with the same time and name look like one that is stored. Only the note tells that one is missing.
        is_missing_event = (
            listed_file is not None and file.content_type == 'html' and id(listed_file) not in ids_of_changed_files
        )
        listed_file = listed_file or listed_files.take(pending.course_id, file)
        if listed_file is not None and not is_missing_event:
            if id(listed_file) in ids_of_changed_files:
                # What Moodle lists now is newer.
                listed_file.pending_id = file.pending_id
                listed_file.was_missed = file.was_missed
            else:
                database.forget_pending_file(file)
            continue
        if pending.waits or not _is_wanted(file, config):
            continue
        if find_copied_file(file) is not None:
            # The token must not reach the site that was configured when the file was noted.
            download_url = build_download_url(moodle_url, file.content_fileurl)
            if download_url is None:
                skipped_files += 1
                continue
            file.content_fileurl = download_url

        file.may_be_gone = True
        if pending.course_id not in change_of:
            course = course_of[pending.course_id]
            change_of[course.id] = Course(course.id, course.fullname)
            changes.append(change_of[course.id])
        change_of[pending.course_id].files.append(file)

    if skipped_files > 0:
        logging.warning('%d files of earlier runs are skipped, because they are on another site', skipped_files)
    return changes


class _ListedFiles:
    "Each file that Moodle lists belongs to one noted file at most."

    def __init__(self, courses: list[Course]):
        self._files_of_key: dict[tuple, list[File]] = {}
        for course in courses:
            for file in course.files:
                self._files_of_key.setdefault((course.id, *_key(file)), []).append(file)

    def take(self, course_id: int, noted_file: File, with_same_content: bool = False) -> File | None:
        files = self._files_of_key.get((course_id, *_key(noted_file)), [])
        for position, file in enumerate(files):
            # The hash of an event is that of an empty text.
            if not with_same_content or (file.hash, file.html_content) == (noted_file.hash, noted_file.html_content):
                return files.pop(position)
        return None


def _is_wanted(file: File, config: ConfigHelper) -> bool:
    if file.module_modname.endswith('calendar'):
        return config.get_download_calendars()
    return config.get_download_forums()


def _key(file: File) -> tuple[str, ...]:
    # str(), because Moodle can send values of any type
    return tuple(str(value) for value in _identify(file))


def _identify(file: File) -> tuple:
    moodle_file = parse_pluginfile_url(file.content_fileurl)
    if moodle_file is not None and file.content_type != 'description-url':
        # Without the site, because its address can change, and without the folder, because it contains the subject of
        # a discussion.
        return (file.module_id, file.content_type, moodle_file.path)
    if file.content_type == 'description' and file.content_fileurl:
        return (file.module_id, file.content_type, file.content_fileurl)
    # Several posts can have the same link.
    return (file.module_id, file.content_type, file.content_fileurl, file.content_filepath, file.content_filename)
