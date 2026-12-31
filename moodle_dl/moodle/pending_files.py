"""
Files that Moodle lists only once and that did not arrive. The next run asks forums only for newer posts, so a file
whose download failed, was stopped or was never tried would otherwise be lost. The same holds for a file that the user
skipped.
"""

import logging
from collections.abc import Collection, Iterable

from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.file_comparison import can_be_listed_only_once
from moodle_dl.moodle.always_skip import always_skip_key, always_skip_key_without_type
from moodle_dl.moodle.moved_addresses import MovedAddresses
from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.moodle.pluginfile import build_download_url, find_copied_file, parse_pluginfile_url
from moodle_dl.moodle.result_builder import shorten_link_name
from moodle_dl.moodle.saved_posts import parse_post_id
from moodle_dl.types import Course, File, MoodleURL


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
    ]
    if noted_files:
        database.store_pending_files(noted_files)


def add_pending_files(
    changes: list[Course],
    courses: list[Course],
    database: StateRecorder,
    config: ConfigHelper,
    moodle_url: MoodleURL,
    moved_addresses: MovedAddresses,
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
    always_skip_files = config.get_always_skip_files()
    skipped_files = 0
    for pending in pending_files:
        file = pending.file
        if _is_link(file) and _is_page_of_a_moodle(file):
            _use_current_address(file, pending.course_id, moved_addresses, always_skip_files)
        listed_file = listed_files.take(pending.course_id, file)
        if listed_file is not None:
            if id(listed_file) in ids_of_changed_files:
                # What Moodle lists now is newer.
                listed_file.pending_id = file.pending_id
            else:
                database.forget_pending_file(file)
            continue
        if pending.waits or not _is_wanted(file, config):
            continue
        if find_copied_file(file) is not None:
            # The token must not reach the site that was configured when the file was noted.
            download_url = build_download_url(moodle_url, moved_addresses.current_address_of(file.content_fileurl))
            if download_url is None:
                skipped_files += 1
                continue
            file.content_fileurl = download_url
        elif _needs_cookies_elsewhere(file, moodle_url):
            skipped_files += 1
            continue

        file.may_be_gone = True
        if pending.course_id not in change_of:
            course = course_of[pending.course_id]
            change_of[course.id] = Course(course.id, course.fullname, naming=course.naming)
            changes.append(change_of[course.id])
        change_of[pending.course_id].files.append(file)

    if skipped_files > 0:
        logging.warning(
            '%d files of earlier runs are skipped, because they are on another site.'
            ' A full scan (`moodle-dl --full-sync`) finds those that this Moodle still has.',
            skipped_files,
        )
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


def _is_link(file: File) -> bool:
    return file.content_type == 'description-url'


def _use_current_address(
    link: File, course_id: int, moved_addresses: MovedAddresses, always_skip_files: Collection[str]
) -> None:
    old_address = link.content_fileurl
    link.content_fileurl = moved_addresses.current_address_of(old_address)
    is_skipped = always_skip_key(course_id, link) in always_skip_files or (
        always_skip_key_without_type(course_id, link) in always_skip_files
    )
    # The user has skipped it under its old name.
    if not is_skipped and link.content_filename == shorten_link_name(str(old_address)):
        link.content_filename = shorten_link_name(str(link.content_fileurl))


def _is_page_of_a_moodle(file: File) -> bool:
    "Of the one that was configured when the file was noted"
    return file.module_modname.startswith('cookie_mod')


def _needs_cookies_elsewhere(file: File, moodle_url: MoodleURL) -> bool:
    return _is_page_of_a_moodle(file) and find_path_on_moodle(str(file.content_fileurl), moodle_url) is None


def _is_wanted(file: File, config: ConfigHelper) -> bool:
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
    if moodle_file is not None and not _is_link(file):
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
    if _is_link(file):
        # Several posts can have the same link. Its name says nothing more, and can still have a former address.
        return (*kind, file.content_fileurl, file.content_filepath)
    return (*kind, file.content_fileurl, file.content_filepath, file.content_filename)
