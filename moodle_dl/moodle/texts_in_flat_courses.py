"""
Without folders for the sections, a text stays at its place when its section gets another name. The comparison knows a
text only by the names of its sections, so it would save a second copy beside the first one.
"""

from copy import copy

from moodle_dl.database import StateRecorder
from moodle_dl.file_comparison import files_have_same_path
from moodle_dl.types import Course, File


def follow_sections_of_texts_in_flat_courses(courses: list[Course], database: StateRecorder) -> None:
    """
    Give the entries of texts the section that Moodle lists now. A text that changed too is then a new version.
    @param courses: What Moodle lists now, with the options of the courses
    """
    flat_courses = [course for course in courses if not course.create_directory_structure]
    if not flat_courses:
        return
    saved_files = {course.id: course.files for course in database.get_stored_files()}
    for course in flat_courses:
        database.store_sections(_find_entries_to_change(course.files, saved_files.get(course.id, [])))


def _find_entries_to_change(listed_files: list[File], entries: list[File]) -> list[File]:
    "@return: Copies of the entries, with their new sections"
    entries_of_key: dict[tuple, list[File]] = {}
    for entry in filter(_is_text, entries):
        entries_of_key.setdefault(_key(entry), []).append(entry)

    changed_entries = []
    for file in filter(_is_text, listed_files):
        entries_of_file = entries_of_key.get(_key(file), [])
        if any(files_have_same_path(file, entry) for entry in entries_of_file):
            continue
        for entry in entries_of_file:
            changed_entry = copy(entry)
            changed_entry.section_id = file.section_id
            changed_entry.section_name = file.section_name
            changed_entry.parent_section_name = file.parent_section_name
            if files_have_same_path(file, changed_entry):
                changed_entries.append(changed_entry)
                entries_of_file.remove(entry)
                break
    return changed_entries


def _is_text(file: File) -> bool:
    return file.content_type in ('description', 'html') and not file.has_instance_id


def _key(file: File) -> tuple:
    # All section summaries have the module id 0.
    return file.module_id, file.content_type, file.section_id if file.module_id == 0 else None
