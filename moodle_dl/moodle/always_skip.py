from typing import List

from moodle_dl.types import Course, File


def always_skip_key(course_id: int, file: File) -> str:
    "The entry in always_skip_files that identifies a file across runs."
    return f'{course_id}::{file.module_id}::{file.content_type}::{file.content_filepath}::{file.content_filename}'


def always_skip_key_without_type(course_id: int, file: File) -> str:
    "The older form of an entry. A module's description and its file can share it."
    return f'{course_id}::{file.module_id}::{file.content_filepath}::{file.content_filename}'


def find_always_skipped_files(course: Course, always_skip_files: List[str]) -> List[File]:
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
        key_without_type = always_skip_key_without_type(course.id, file)
        is_ambiguous_description = file.content_type == 'description' and key_without_type in keys_of_real_files
        if always_skip_key(course.id, file) in entries or (
            key_without_type in entries and not is_ambiguous_description
        ):
            skipped.append(file)
    return skipped


def remove_always_skipped_files(courses: List[Course], always_skip_files: List[str]) -> List[Course]:
    "Remove the files the user chose to always skip, and courses without any file left."
    if not always_skip_files:
        return courses

    for course in courses:
        skipped_ids = {id(file) for file in find_always_skipped_files(course, always_skip_files)}
        course.files = [file for file in course.files if id(file) not in skipped_ids]
    return [course for course in courses if course.files]
