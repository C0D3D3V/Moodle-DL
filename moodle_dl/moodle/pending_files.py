"""
Files that Moodle lists only once and that did not arrive. The next run asks forums only for newer posts, so a file
whose download failed, was stopped or was never tried would otherwise be lost.
"""

from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.pluginfile import parse_pluginfile_url
from moodle_dl.types import Course, File


def add_pending_files(
    changes: list[Course], courses: list[Course], database: StateRecorder, config: ConfigHelper
) -> list[Course]:
    """
    @param courses: What Moodle lists now
    @return: The changes with the files of earlier runs that did not arrive yet
    """
    course_of = {course.id: course for course in courses}
    change_of = {course.id: course for course in changes}
    for pending in database.get_pending_files():
        course = course_of.get(pending.course_id)
        if course is None:
            continue
        change = change_of.get(course.id) or Course(course.id, course.fullname)
        listed_file = _find_same_file(change.files, pending.file)
        if listed_file is not None:
            # What Moodle lists now is newer.
            listed_file.pending_id = pending.file.pending_id
            continue
        if pending.waits or not _is_wanted(pending.file, config):
            continue
        pending.file.may_be_gone = True
        change.files.append(pending.file)
        if course.id not in change_of:
            change_of[course.id] = change
            changes.append(change)
    return changes


def _is_wanted(file: File, config: ConfigHelper) -> bool:
    if file.module_modname.endswith('calendar'):
        return config.get_download_calendars()
    return config.get_download_forums()


def _find_same_file(files: list[File], pending_file: File) -> File | None:
    key = _key(pending_file)
    return next((file for file in files if not file.deleted and _key(file) == key), None)


def _key(file: File) -> tuple:
    # The path contains the subject of a discussion, which can change.
    address = parse_pluginfile_url(file.content_fileurl) or file.content_fileurl
    return (file.module_id, file.content_type, address or (file.content_filepath, file.content_filename))
