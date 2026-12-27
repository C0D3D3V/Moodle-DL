"""
Files of Moodle that are shown or linked in a text. Moodle does not list them for every activity, so they are found by
their address. Each file is downloaded once per course, also if several texts show it or an activity lists it.
"""

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE, PluginFile, find_copied_file, parse_pluginfile_url
from moodle_dl.types import Course, File


def remove_repeated_embedded_files(files: list[File]) -> list[File]:
    "@param files: All files of a course as Moodle shows it now"
    known_files = {find_copied_file(file) for file in files if file.content_type != EMBEDDED_FILE_TYPE}
    result = []
    for file in files:
        if file.content_type == EMBEDDED_FILE_TYPE:
            moodle_file = find_copied_file(file)
            if moodle_file in known_files:
                continue
            known_files.add(moodle_file)
        result.append(file)
    return result


def match_embedded_files_with_archive(changes: list[Course], database: StateRecorder) -> list[Course]:
    """
    Remove new embedded files that the archive already has, for example as the attachment of an old forum post, which a
    sync does not load again. If the archive has a link for the address, the file becomes its new version, so that a
    shortcut or a saved error message does not stay as if it were the file.
    """
    if not any(_is_new_embedded_file(file) for course in changes for file in course.files):
        return changes

    archived_files: dict[int, list[File]] = {}
    for stored_course in [*database.get_deleted_moodle_files_on_disk(), *database.get_stored_files()]:
        archived_files.setdefault(stored_course.id, []).extend(stored_course.files)

    for course in changes:
        files = archived_files.get(course.id, [])
        copied_paths = {_path_on_moodle(find_copied_file(file)) for file in files}
        links = {
            _path_on_moodle(parse_pluginfile_url(file.content_fileurl)): file
            for file in files
            if file.content_type == 'description-url'
        }

        replaced_link_ids = set()
        kept_files = []
        for file in course.files:
            if _is_new_embedded_file(file):
                path = _path_on_moodle(find_copied_file(file))
                if path in copied_paths:
                    continue
                if path in links:
                    file.modified = True
                    file.old_file = links[path]
                    replaced_link_ids.add(links[path].file_id)
            kept_files.append(file)
        course.files = [file for file in kept_files if not (file.deleted and file.file_id in replaced_link_ids)]
    return [course for course in changes if course.files]


def _is_new_embedded_file(file: File) -> bool:
    return file.content_type == EMBEDDED_FILE_TYPE and not (file.deleted or file.modified or file.moved)


def _path_on_moodle(moodle_file: PluginFile | None) -> str | None:
    "Without the site, because its address can change."
    return moodle_file.path if moodle_file is not None else None
