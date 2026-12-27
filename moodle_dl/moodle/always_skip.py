from typing import List

from moodle_dl.types import Course, File


def always_skip_key(course_id: int, file: File) -> str:
    "The entry in always_skip_files that identifies a file across runs."
    return f'{course_id}::{file.module_id}::{file.content_filepath}::{file.content_filename}'


def remove_always_skipped_files(courses: List[Course], always_skip_files: List[str]) -> List[Course]:
    """
    Remove the files the user chose to always skip, and courses without any file left.
    Files deleted on Moodle stay, so that the deletion is still recorded.
    """
    skipped_keys = set(always_skip_files)
    if not skipped_keys:
        return courses

    for course in courses:
        course.files = [
            file for file in course.files if file.deleted or always_skip_key(course.id, file) not in skipped_keys
        ]
    return [course for course in courses if course.files]
