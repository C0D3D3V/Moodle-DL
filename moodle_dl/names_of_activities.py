"""Which paths contain the name of an activity, so that they change when a teacher gives it another one."""

import re
from copy import copy

from moodle_dl.file_naming import FileNaming
from moodle_dl.types import Course, File
from moodle_dl.utils import PathTools as PT

MODULES_WITH_OWN_FOLDER = (
    'assign',
    'book',
    'data',
    'folder',
    'forum',
    'imscp',
    'lesson',
    'page',
    'quiz',
    'workshop',
)

# A restricted name has underscores and no brackets.
_ATTEMPT = re.compile(r'attempt[ _](\d+)[ _](\w+?)\)?$')


def has_own_folder(file: File) -> bool:
    "Also a link or a picture in a text of the activity, whose modname has a prefix"
    return file.module_modname.endswith(MODULES_WITH_OWN_FOLDER)


def find_role(file: File, filename: str | None = None) -> str | None:
    """
    @param filename: Another name of the same file, None for its content_filename
    @return: What the file is in its activity, if it is named after the activity. None if its name does not change with
        that of the activity.
    """
    filename = file.content_filename if filename is None else filename
    if file.content_type == 'html':
        if file.module_modname == 'page':
            return 'page'
        if file.module_modname == 'lesson':
            return 'feedback' if _is_name_of_feedback_page(str(filename), str(file.module_name)) else 'page'
        attempt = _ATTEMPT.search(str(filename)) if file.module_modname == 'quiz' else None
        return f'attempt {attempt[1]} {attempt[2]}' if attempt is not None else None
    if file.content_type == 'description' and filename == file.module_name:
        # Moodle names a label after its text, so only the same text shows that it is the same one.
        return f'label {file.hash}' if file.module_modname == 'label' else 'text'
    return None


def build_name_of_feedback_page(naming: FileNaming, lesson_name: str) -> str:
    "Never the name of the page of the lesson itself, also if the name of the lesson is too long for both"
    page_name = naming.to_valid_name(f'{lesson_name} (feedback)', is_file=False)
    if page_name != naming.to_valid_name(lesson_name, is_file=False):
        return page_name
    ending = naming.to_valid_name('x (feedback)', is_file=False).removeprefix('x')
    max_length = PT.MAX_NAME_LENGTH - PT.length_in_file_system(ending)
    return naming.to_valid_name(lesson_name, is_file=False, max_length=max_length) + ending


def _is_name_of_feedback_page(filename: str, lesson_name: str) -> bool:
    # The name of a lesson can have the word too, also behind the place where it is cut.
    if filename.count('feedback') > lesson_name[: PT.MAX_NAME_LENGTH].count('feedback'):
        return True
    # Only the ending has made it too long.
    return filename.endswith((PT.ELLIPSIS, '...')) and PT.length_in_file_system(lesson_name) <= PT.MAX_NAME_LENGTH


def is_path_outdated(course: Course, file: File, entry: File) -> bool:
    """
    @param file: What Moodle lists now
    @param entry: Of the same file in the archive
    @return: Whether the path of the entry contains a former name of the activity
    """
    if file.module_name == entry.module_name or not (_has_name(course, file) and _has_name(course, entry)):
        return False
    role = find_role(entry)
    if role is not None and role == find_role(file):
        if is_other_name(course.naming, file.content_filename, entry.content_filename, is_file=True):
            return True
    return (
        course.create_directory_structure
        and has_own_folder(file)
        and is_other_name(course.naming, file.module_name, entry.module_name, is_file=False)
    )


def _has_name(course: Course, file: File) -> bool:
    "Without a name, an activity has no folder. So a first name moves nothing, and its files stay together."
    return isinstance(file.module_name, str) and course.naming.to_valid_name(file.module_name, is_file=False) != ''


def has_other_name(course: Course, file: File, entry: File) -> bool:
    """
    @return: Whether the file moves because of the name of its activity: its path contains a former one, or it is a link
        that Moodle names after the activity
    """
    if file.activity_key != entry.activity_key:
        return False
    is_renamed_link = file.module_modname.startswith('url') and file.section_path == entry.section_path
    return is_path_outdated(course, file, entry) or (is_renamed_link and file.module_name != entry.module_name)


def is_other_name(naming: FileNaming, name: object, old_name: object, is_file: bool) -> bool:
    if name == old_name or not isinstance(name, str) or not isinstance(old_name, str):
        return False
    valid_name, old_valid_name = (naming.to_valid_name(text, is_file) for text in (name, old_name))
    return '' not in (valid_name, old_valid_name) and valid_name != old_valid_name


def follow_new_name(course: Course, entry: File) -> File | None:
    """
    @param entry: Of a file that Moodle does not list, although it can still exist
    @return: The same file under the present name of its activity, None if its path stays
    """
    if entry.has_instance_id or entry.module_id not in course.names_of_activities:
        return None
    file = copy(entry)
    file.module_name = course.names_of_activities[entry.module_id]
    file.content_filename = _build_new_filename(course, file, entry)
    file.is_only_in_archive = True
    return file if is_path_outdated(course, file, entry) else None


def _build_new_filename(course: Course, file: File, entry: File) -> str:
    "For a file that is named after its activity"
    filename = entry.content_filename
    if find_role(entry) is None or not isinstance(file.module_name, str):
        return filename
    if filename == entry.module_name:
        return file.module_name
    if find_role(entry) == 'feedback':
        return build_name_of_feedback_page(course.naming, file.module_name)
    old_start = course.naming.to_valid_name(entry.module_name, is_file=False)
    if not filename.startswith(old_start):
        return filename
    return course.naming.to_valid_name(file.module_name + filename.removeprefix(old_start), is_file=False)
