"""
Files of Moodle that are shown or linked in a text. Moodle does not list them for every activity, so they are found by
their address. Each file is downloaded once per course, also if several texts show it or an activity lists it.
"""

import json
import os
from collections.abc import Collection

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.always_skip import find_always_skipped_files
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE, build_download_url, find_copied_file, parse_pluginfile_url
from moodle_dl.types import Course, File, MoodleURL

# Error messages of Moodle are much shorter.
_MAX_ERROR_ANSWER_BYTES = 100_000


def settle_embedded_files(
    changes: list[Course], database: StateRecorder, moodle_url: MoodleURL, always_skip_files: list[str]
) -> list[Course]:
    """
    Decide which of the new embedded files are downloaded, and what happens to the links that older versions saved for
    them.
    @param changes: Only files that pass the options, because a file that is not downloaded can not replace another one
    @return: The changes without files that the archive has or that arrive at another place. The files the user always
             skips stay, so that a preview can show them.
    """
    if not any(_is_new_embedded_file(file) or _is_move_between_posts(file) for c in changes for file in c.files):
        return changes

    archived_files: dict[int, list[File]] = {}
    for stored_course in [*database.get_stored_files(), *database.get_deleted_moodle_files_on_disk()]:
        archived_files.setdefault(stored_course.id, []).extend(stored_course.files)

    for course in changes:
        course.files = [file for file in course.files if not _is_move_between_posts(file)]
        archive = archived_files.get(course.id, [])
        skipped_ids = {id(file) for file in find_always_skipped_files(course, always_skip_files)}
        _remove_known_files(course, archive, skipped_ids)
        _replace_links(course, archive, skipped_ids, database, moodle_url)
    return [course for course in changes if course.files]


def _remove_known_files(course: Course, archive: list[File], skipped_ids: Collection[int]) -> None:
    listed_files = [file for file in course.files if not _is_new_embedded_file(file) and id(file) not in skipped_ids]
    known_paths = {_path_on_moodle(file) for file in [*archive, *listed_files]}
    kept_files = []
    for file in course.files:
        if _is_new_embedded_file(file) and id(file) not in skipped_ids:
            path = _path_on_moodle(file)
            if path in known_paths:
                continue
            known_paths.add(path)
        kept_files.append(file)
    course.files = kept_files


def _replace_links(
    course: Course, archive: list[File], skipped_ids: Collection[int], database: StateRecorder, moodle_url: MoodleURL
) -> None:
    """
    A link that an older version saved is a shortcut, an error message, or the file itself. The file is taken over.
    Everything else becomes the old version of the new file.
    """
    links_by_path: dict[str, list[File]] = {}
    for file in archive:
        if file.content_type == 'description-url':
            url = build_download_url(moodle_url, file.content_fileurl)
            if url is not None:
                links_by_path.setdefault(parse_pluginfile_url(url).path, []).append(file)

    settled_link_ids = set()
    kept_files = []
    for file in course.files:
        links = links_by_path.get(_path_on_moodle(file), []) if _is_new_embedded_file(file) else []
        if not links or id(file) in skipped_ids:
            kept_files.append(file)
            continue
        settled_link_ids.update(link.file_id for link in links)
        downloaded_link = next((link for link in links if _was_downloaded_with_token(link)), None)
        if downloaded_link is not None:
            database.replace_link_with_file(downloaded_link, file)
            continue
        file.modified = True
        file.old_file = links[0]
        for link, older_link in zip(links, links[1:], strict=False):
            link.old_file = older_link
        kept_files.append(file)
    course.files = [file for file in kept_files if not (file.deleted and file.file_id in settled_link_ids)]


def _is_new_embedded_file(file: File) -> bool:
    return file.content_type == EMBEDDED_FILE_TYPE and not (file.deleted or file.modified or file.moved)


def _is_move_between_posts(file: File) -> bool:
    # Moodle lists only new posts, so the picture of an old post that a new one shows again has not moved.
    return file.content_type == EMBEDDED_FILE_TYPE and file.moved and file.module_modname.endswith('forum')


def _path_on_moodle(file: File) -> str | None:
    "Without the site, because its address can change."
    moodle_file = find_copied_file(file)
    return moodle_file.path if moodle_file is not None else None


def _was_downloaded_with_token(link: File) -> bool:
    if not link.module_modname.startswith('index_mod-') or not os.path.isfile(link.saved_to):
        return False
    try:
        if os.path.getsize(link.saved_to) > _MAX_ERROR_ANSWER_BYTES:
            return True
        with open(link.saved_to, 'rb') as file:
            answer = json.loads(file.read())
    except OSError:
        return False
    except ValueError:
        return True
    return not (isinstance(answer, dict) and 'errorcode' in answer)
