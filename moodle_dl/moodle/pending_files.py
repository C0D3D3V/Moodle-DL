"""
Files that Moodle lists only once and that did not arrive. The next run asks forums only for newer posts, so a file
whose download failed, was stopped or was never tried would otherwise be lost. The same holds for a file that the user
skipped.
"""

import logging
from collections.abc import Iterable

from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.file_comparison import can_be_listed_only_once
from moodle_dl.moodle.pluginfile import build_download_url, find_copied_file, parse_pluginfile_url
from moodle_dl.moodle.saved_posts import parse_post_id
from moodle_dl.moodle.wanted_activities import WantedActivities
from moodle_dl.names_of_activities import is_path_outdated
from moodle_dl.types import Course, File, MoodleURL, is_section_excluded


def note_files_listed_only_once(files: Iterable[tuple[int, File]], database: StateRecorder) -> None:
    """
    The next run finds the files again until they are saved. Call it before a download starts, and with the files that
    the user skips.
    @param files: Pairs of a course id and a new or changed file. Files that Moodle always lists are left out.
    """
    noted_files = [
        (course_id, file)
        for course_id, file in files
        if can_be_listed_only_once(file)
        # Moodle lists the intro of a forum in each run.
        and not (file.is_optional_description or file.replaces_error_answer)
        # Its entry stays as it is until the file has moved.
        and not file.is_move_to_new_name
    ]
    if noted_files:
        database.store_pending_files(noted_files)


def add_pending_files(
    changes: list[Course],
    courses: list[Course],
    database: StateRecorder,
    config: ConfigHelper,
    wanted_activities: WantedActivities,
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
    skipped_files = 0
    for pending in pending_files:
        file = pending.file
        listed_file = listed_files.take(pending.course_id, file)
        if listed_file is not None:
            if id(listed_file) in ids_of_changed_files:
                # What Moodle lists now is newer.
                listed_file.pending_id = file.pending_id
            else:
                database.forget_pending_file(file)
            continue
        if pending.waits or not _is_switched_on(file, config):
            continue
        course = course_of[pending.course_id]
        if file.has_instance_id or file.module_id in course.names_of_activities:
            section_id = wanted_activities.find_wanted_section(course.id, file)
        else:
            # Moodle does not list it, for example in a hidden section, so only the note knows its section.
            is_excluded = is_section_excluded(file.section_id, config.get_excluded_sections(course.id))
            section_id = None if is_excluded else file.section_id
        if section_id is None:
            continue
        if not file.has_instance_id:
            # MoodleService.filter_courses() looks at it, and a teacher can have moved the forum since.
            file.section_id = section_id
        if find_copied_file(file) is not None:
            # The token must not reach the site that was configured when the file was noted.
            download_url = build_download_url(moodle_url, file.content_fileurl)
            if download_url is None:
                skipped_files += 1
                continue
            file.content_fileurl = download_url

        file.may_be_gone = True
        if not file.has_instance_id:
            file.module_name = course.names_of_activities.get(file.module_id) or file.module_name
        if file.old_file is not None:
            file.has_renamed_activity = is_path_outdated(course, file, file.old_file)
        if pending.course_id not in change_of:
            change_of[course.id] = Course(course.id, course.fullname, naming=course.naming)
            changes.append(change_of[course.id])
        change = change_of[pending.course_id]
        if file.old_file is not None:
            # The new version takes the old one along.
            change.files = [
                other
                for other in change.files
                if not (other.is_only_in_archive and other.old_file.file_id == file.old_file.file_id)
            ]
        change.files.append(file)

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

    def take(self, course_id: int, noted_file: File) -> File | None:
        files = self._files_of_key.get((course_id, *_key(noted_file)), [])
        for position, file in enumerate(files):
            if are_of_same_activity(file, noted_file):
                return files.pop(position)
        return None


def are_of_same_activity(file: File, noted_file: File) -> bool:
    if noted_file.has_instance_id:
        # Moodle lists the file with the course module id now, so only the type and the name of the activity are left.
        return (file.module_modname, file.module_name) == (noted_file.module_modname, noted_file.module_name)
    return file.activity_key == noted_file.activity_key


def _is_switched_on(file: File, config: ConfigHelper) -> bool:
    if file.module_modname.endswith('calendar'):
        return config.get_download_calendars()
    return config.get_download_forums()


def _key(file: File) -> tuple[str, ...]:
    # str(), because Moodle can send values of any type
    return tuple(str(value) for value in _identify(file))


def _identify(file: File) -> tuple:
    # The intro of a forum can show the picture of a post, and a filter can drop it there.
    kind = (file.content_type, file.has_optional_text)
    moodle_file = parse_pluginfile_url(file.content_fileurl)
    if moodle_file is not None and file.content_type != 'description-url':
        # Without the site, because its address can change, and without the folder, because it contains the subject of
        # a discussion.
        return (*kind, moodle_file.path)
    post_id = parse_post_id(file.content_filename) if file.module_modname == 'forum' else None
    if file.content_type == 'description' and post_id is not None:
        return (*kind, post_id)
    if file.content_type == 'description' and file.content_fileurl:
        return (*kind, file.content_fileurl)
    if file.module_modname == 'calendar':
        # Notes of older versions have no address.
        return (*kind, file.content_filepath, file.content_filename)
    # Several posts can have the same link.
    return (*kind, file.content_fileurl, file.content_filepath, file.content_filename)
