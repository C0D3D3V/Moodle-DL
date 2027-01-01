"""
Files of Moodle that are shown or linked in a text. Moodle does not list them for every activity, so they are found by
their address. Each file is downloaded once per course, also if several texts show it or an activity lists it.
"""

import os
from collections.abc import Collection
from dataclasses import replace
from urllib.parse import quote

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.always_skip import find_always_skipped_files
from moodle_dl.moodle.error_answers import load_saved_error_answer
from moodle_dl.moodle.pluginfile import (
    EMBEDDED_FILE_TYPE,
    PluginFile,
    build_download_url,
    find_copied_file,
    parse_pluginfile_url,
)
from moodle_dl.moodle.saved_error_answers import has_error_instead_of_file
from moodle_dl.types import Course, File, MoodleURL


def settle_embedded_files(
    changes: list[Course], database: StateRecorder, moodle_url: MoodleURL, always_skip_files: list[str]
) -> list[Course]:
    """
    Decide which of the new embedded files are downloaded, and what happens to the links that older versions saved for
    them. Files that an older version downloaded for a link are stored as files in the database, also for a preview.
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
    listed_files = [
        file
        for file in course.files
        if not (file.deleted or _is_new_embedded_file(file)) and id(file) not in skipped_ids
    ]
    new_addresses: dict[PluginFile, set[PluginFile]] = {}
    for file in course.files:
        if _is_new_embedded_file(file) and (address := _file_on_moodle(file)) is not None:
            new_addresses.setdefault(address.without_revision(), set()).add(address)
    known_paths = {path for file in listed_files for path in _find_paths_served_by(file, new_addresses)}
    for entry in archive:
        paths = _find_paths_served_by(entry, new_addresses)
        if paths and not has_error_instead_of_file(entry):
            known_paths |= paths
    kept_files = []
    for file in course.files:
        if _is_new_embedded_file(file) and id(file) not in skipped_ids:
            path = _path_on_moodle(file)
            if path in known_paths:
                continue
            known_paths.add(path)
        kept_files.append(file)
    course.files = kept_files


def _find_paths_served_by(entry: File, addresses: dict[PluginFile, set[PluginFile]]) -> set[str]:
    "@param addresses: By the file without its revision"
    copy = _file_on_moodle(entry)
    if copy is None:
        return set()
    return {
        address.path for address in addresses.get(copy.without_revision(), ()) if copy.is_at_least_as_new_as(address)
    }


def _replace_links(
    course: Course, archive: list[File], skipped_ids: Collection[int], database: StateRecorder, moodle_url: MoodleURL
) -> None:
    """
    A link that an older version saved is a shortcut, an error message, or the file itself. The file is taken over.
    Everything else becomes the old version of the new file.
    """
    new_paths = {_path_on_moodle(file) for file in course.files if _is_new_embedded_file(file)}
    links_by_path = _find_links_to_files(archive, new_paths, moodle_url)
    settled_link_ids = set()
    kept_files = []
    for file in course.files:
        links = links_by_path.get(_path_on_moodle(file), []) if _is_new_embedded_file(file) else []
        if not links or id(file) in skipped_ids:
            kept_files.append(file)
            continue
        settled_link_ids.update(link.file_id for link in links)
        # The file itself comes first, because the others become its old versions.
        links.sort(key=lambda link: not _is_the_file_itself(link, file))
        for link, older_link in zip(links, links[1:], strict=False):
            link.old_file = older_link
        if _is_the_file_itself(links[0], file):
            database.replace_link_with_file(links[0], file)
        else:
            file.modified = True
            file.old_file = links[0]
            kept_files.append(file)
    course.files = [file for file in kept_files if not (file.deleted and file.file_id in settled_link_ids)]


def _find_links_to_files(
    archive: list[File], new_paths: Collection[str | None], moodle_url: MoodleURL
) -> dict[str, list[File]]:
    "@return: The links by the path of the new file they lead to. Each link leads to one file only."
    links_by_path: dict[str, list[File]] = {}
    for link in archive:
        if link.content_type != 'description-url':
            continue
        # Older versions stored the address decoded, so a "#" or "?" in it most likely belongs to the name.
        for address in (quote(link.content_fileurl, safe=':/'), link.content_fileurl):
            url = build_download_url(moodle_url, address)
            path = parse_pluginfile_url(url).path if url is not None else None
            if path is not None and path in new_paths:
                links_by_path.setdefault(path, []).append(link)
                break
    return links_by_path


def _is_new_embedded_file(file: File) -> bool:
    return file.content_type == EMBEDDED_FILE_TYPE and not (file.deleted or file.modified or file.moved)


def _is_move_between_posts(file: File) -> bool:
    # Moodle lists only new posts, so the picture of an old post that a new one shows again has not moved. The intro
    # of a forum is always listed. It is the text that is optional.
    return (
        file.content_type == EMBEDDED_FILE_TYPE
        and file.moved
        and file.module_modname.endswith('forum')
        and not file.has_optional_text
    )


def _path_on_moodle(file: File) -> str | None:
    moodle_file = _file_on_moodle(file)
    return moodle_file.path if moodle_file is not None else None


def _file_on_moodle(file: File) -> PluginFile | None:
    "Without the site, because its address can change."
    moodle_file = find_copied_file(file)
    return replace(moodle_file, site='') if moodle_file is not None else None


def _is_the_file_itself(link: File, file: File) -> bool:
    """
    Versions before 2.2.0.9 downloaded some links with the token. In doubt the answer is no: then the file is
    downloaded, and what is there stays as its old version.
    """
    if not link.module_modname.startswith('index_mod-') or _extension(link.saved_to) != _extension(
        file.content_filename
    ):
        return False
    try:
        return os.path.getsize(link.saved_to) > 0 and load_saved_error_answer(link.saved_to) is None
    except OSError:
        return False


def _extension(path: str) -> str:
    # Older versions gave an error page the extension ".html".
    return os.path.splitext(path)[1].lower()
