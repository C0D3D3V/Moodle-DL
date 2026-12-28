"""
A full sync lists every saved post again. Its author, discussion or section can have another name by now, so this step
comes before the comparison, which knows files only by their names. A normal sync lists the posts of a discussion again
if one is new, and entries can have the instance id of the forum.
"""

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.pluginfile import parse_pluginfile_url
from moodle_dl.moodle.saved_posts import parse_post_id
from moodle_dl.types import Course, File


def use_places_of_saved_posts(courses: list[Course], database: StateRecorder, is_full_sync: bool) -> None:
    """
    Give each listed text and attachment of a saved post the folder and the name it has in the archive.
    @param courses: What Moodle lists now
    @param is_full_sync: Otherwise only entries with an instance id count
    """
    saved_files = {course.id: course.files for course in database.get_stored_files()}
    for course in courses:
        # Archives can have several copies of a post. The last one is the newest.
        entry_of_key = {
            _key_of_post(entry): entry
            for entry in saved_files.get(course.id, [])
            if is_full_sync or entry.has_instance_id
        }
        for file in course.files:
            key = _key_of_post(file)
            if key is not None and key in entry_of_key:
                _use_place(file, entry_of_key[key])


def _use_place(file: File, entry: File) -> None:
    file.module_id = entry.module_id
    if entry.has_instance_id:
        file.section_id = entry.section_id
    file.module_name = entry.module_name
    file.section_name = entry.section_name
    file.content_filepath = entry.content_filepath
    file.content_filename = entry.content_filename
    if file.content_type == 'description' and entry.hash in (None, file.hash):
        # The same text. Moodle before 3.7 sends the time of the last change, later versions that of the creation.
        file.hash = entry.hash
        file.content_timemodified = entry.content_timemodified


def _key_of_post(file: File) -> tuple | None:
    "@return: What identifies the text or an attachment of a post, None for everything else"
    if file.module_modname != 'forum':
        return None
    if file.content_type == 'forum_file':
        moodle_file = parse_pluginfile_url(file.content_fileurl)
        return ('attachment', moodle_file.path) if moodle_file is not None else None
    # The placeholder that Moodle sends for a hidden post has no time, neither has the intro of the forum.
    if file.content_type == 'description' and file.content_timemodified != 0:
        post_id = parse_post_id(file.content_filename)
        return ('post', post_id) if post_id is not None else None
    return None
