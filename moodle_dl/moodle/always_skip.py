from moodle_dl.types import Course, File


def always_skip_key(course_id: int, file: File) -> str:
    "The entry in always_skip_files that identifies a file across runs."
    return _key(course_id, file.module_id, file)


def always_skip_key_without_type(course_id: int, file: File) -> str:
    "The older form of an entry. A module's description and its file can share it."
    return _key_without_type(course_id, file.module_id, file)


def _key(course_id: int, module_id: int, file: File) -> str:
    return f'{course_id}::{module_id}::{file.content_type}::{file.content_filepath}::{file.content_filename}'


def _key_without_type(course_id: int, module_id: int, file: File) -> str:
    return f'{course_id}::{module_id}::{file.content_filepath}::{file.content_filename}'


def find_always_skipped_files(course: Course, always_skip_files: list[str]) -> list[File]:
    """
    Return the files of the course the user chose to always skip.
    An entry without a type stands for a description only if no other file in the list shares it.
    Files deleted on Moodle are never returned, so that their deletion is still recorded.
    """
    entries = set(always_skip_files)
    files = [file for file in course.files if not file.deleted]
    keys_of_real_files = {
        always_skip_key_without_type(course.id, file) for file in files if file.content_type != 'description'
    }

    skipped = []
    for file in files:
        is_ambiguous_description = (
            file.content_type == 'description' and always_skip_key_without_type(course.id, file) in keys_of_real_files
        )
        module_ids = [file.module_id] if file.instance_id is None else [file.module_id, file.instance_id]
        if any(
            _key(course.id, module_id, file) in entries
            or (_key_without_type(course.id, module_id, file) in entries and not is_ambiguous_description)
            for module_id in module_ids
        ):
            skipped.append(file)
    return skipped


def remove_always_skipped_files(courses: list[Course], always_skip_files: list[str]) -> list[Course]:
    "Remove the files the user chose to always skip, and courses without any file left."
    if not always_skip_files:
        return courses

    for course in courses:
        skipped_ids = {id(file) for file in find_always_skipped_files(course, always_skip_files)}
        course.files = [file for file in course.files if id(file) not in skipped_ids]
    return [course for course in courses if course.files]
