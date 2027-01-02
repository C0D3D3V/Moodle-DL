"""
Moodle lists saved posts again, all of them in a full sync, and those of a discussion with news in a normal one. The
comparison knows files only by their names and their activity. But an author, a discussion or a section can have another
name by now, and an entry can have the instance id of the forum. If a discussion with news is in the folder that
an older version gave to a subsection, its saved posts stay there together.
"""

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.pluginfile import parse_pluginfile_url
from moodle_dl.moodle.saved_posts import parse_post_id
from moodle_dl.types import Course, File


def use_places_of_saved_posts(courses: list[Course], database: StateRecorder, is_full_sync: bool) -> None:
    """
    Give each listed text, attachment and link of a saved post the folder and the name it has in the archive.
    A link gets them only if its entry has the id of the activity. With an instance id, the two can not be matched.
    @param courses: What Moodle lists now
    @param is_full_sync: Otherwise only entries with an instance id or the section name of an older version count
    """
    saved_files = {course.id: course.files for course in database.get_stored_files()}
    for course in courses:
        # Archives can have several copies of a post. The last one is the newest.
        entry_of_key = {_key_of_post(entry): entry for entry in saved_files.get(course.id, [])}
        for file in course.files:
            key = _key_of_post(file)
            entry = entry_of_key.get(key) if key is not None else None
            if entry is not None and (is_full_sync or entry.has_instance_id or entry.has_section_name_of_older_version):
                _use_place(file, entry)


def _use_place(file: File, entry: File) -> None:
    file.module_id = entry.module_id
    if entry.has_instance_id:
        file.section_id = entry.section_id
        file.module_name = entry.module_name
    file.section_name = entry.section_name
    file.parent_section_name = entry.parent_section_name
    file.content_filepath = entry.content_filepath
    file.content_filename = entry.content_filename
    if file.content_type == 'description' and entry.hash in (None, file.hash):
        # The same text. Moodle before 3.7 sends the time of the last change, later versions that of the creation.
        file.hash = entry.hash
        file.content_timemodified = entry.content_timemodified


def _key_of_post(file: File) -> tuple | None:
    "@return: What identifies the text, an attachment or a link of a post, None for everything else"
    is_link = file.content_type == 'description-url' and file.module_modname.endswith('-description-forum')
    # Without a folder it is a link of the intro.
    if is_link and file.content_filepath.strip('/'):
        return ('link', file.activity_key, file.content_filepath, file.content_fileurl)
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
