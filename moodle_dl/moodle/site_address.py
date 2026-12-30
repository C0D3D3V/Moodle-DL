"""
After a Moodle has moved, its texts and links have the new address, and the archive has the old one. Here both are
compared as if the Moodle had stayed. The archive keeps what it has.
"""

import re
from collections import defaultdict
from collections.abc import Iterator
from itertools import product
from urllib.parse import quote, urlsplit

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.pluginfile import FileEntry, find_copied_file
from moodle_dl.moodle.result_builder import ResultBuilder
from moodle_dl.types import HASH_OF_COMPLETE_HTML, Course, File, MoodleURL

_PAGE_OF_A_MOODLE = re.compile(r'(?P<site>https?://[^/?#]+(?:/[^?#]*?)??)/(?:mod/\w+|course|calendar|user)/\w+\.php')


def replace_address(text: str, old: str, new: str) -> str:
    "@param old: Of a site, without a slash at the end. Also found where it is a part of another address"
    for old_form, new_form in ((old, new), (quote(old, safe=''), quote(new, safe=''))):
        # Not the beginning of a longer host or folder
        pattern = re.escape(old_form) + r'(?![\w-]|[.:]\w)'
        text = re.sub(pattern, new_form.replace('\\', r'\\'), text, flags=re.IGNORECASE)
    return text


def use_saved_addresses(courses: list[Course], database: StateRecorder, moodle_url: MoodleURL) -> None:
    """
    Give each listed text and link that only has another address of the Moodle the values that the archive has. Call it
    before anything compares the files.
    @param courses: What Moodle lists now
    """
    current_sites = _find_sites(file for course in courses for file in course.files)
    current_sites.add(moodle_url.url_for_links.rstrip('/'))
    former_sites = _find_sites(database.get_current_files()) - current_sites
    if not former_sites:
        return
    changes_of_address = list(product(sorted(current_sites), sorted(former_sites)))
    saved_files = {course.id: course.files for course in database.get_stored_files()}
    for course in courses:
        entries = saved_files.get(course.id, [])
        links = {entry.content_fileurl: entry for entry in entries if entry.content_type == 'description-url'}
        texts = defaultdict(list)
        for entry in entries:
            texts[_key(entry)].append(entry)
        for file in course.files:
            if file.content_type == 'description-url':
                _use_saved_link(file, links, changes_of_address)
            elif file.content_type in ('description', 'html'):
                _use_saved_version(file, texts[_key(file)], changes_of_address)


def _key(file: File) -> tuple[str, str]:
    # str(), because Moodle can send values of any type
    return str(file.module_id), str(file.content_type)


def _find_sites(files: Iterator[FileEntry]) -> set[str]:
    return {site for file in files if (site := _find_site(file)) is not None}


def _find_site(file: FileEntry) -> str | None:
    "@return: The address of the Moodle, None if the file does not tell it for sure"
    copied_file = find_copied_file(file)
    if copied_file is not None:
        return f'{urlsplit(file.content_fileurl).scheme}://{copied_file.site}'
    if file.content_type not in ('description', 'html', 'cookie_mod') and not file.module_modname.startswith(
        'cookie_mod-'
    ):
        return None
    page = _PAGE_OF_A_MOODLE.match(str(file.content_fileurl))
    return page['site'] if page is not None else None


def _use_saved_link(file: File, links: dict[str, File], changes_of_address: list[tuple[str, str]]) -> None:
    if file.content_fileurl in links:
        return
    for current_site, former_site in changes_of_address:
        entry = links.get(replace_address(file.content_fileurl, current_site, former_site))
        if entry is not None:
            file.content_fileurl = entry.content_fileurl
            file.content_filename = entry.content_filename
            return


def _use_saved_version(file: File, entries: list[File], changes_of_address: list[tuple[str, str]]) -> None:
    if any((entry.hash, entry.content_filesize) == (file.hash, file.content_filesize) for entry in entries):
        return
    text = str(file.text_content or file.html_content or '')
    for current_site, former_site in changes_of_address:
        text_before = replace_address(text, current_site, former_site)
        size, text_hash = file.content_filesize, file.hash
        if size == len(text):
            size = len(text_before)
        if text_hash is not None:
            text_hash = ResultBuilder.hash_text(replace_address(file.hash_input, current_site, former_site))
        # Without the size, the hash of a page says only that nothing is missing.
        is_hash_enough = text_hash not in (None, HASH_OF_COMPLETE_HTML)
        for entry in entries:
            if entry.hash == text_hash and (is_hash_enough or entry.content_filesize == size):
                file.hash = entry.hash
                file.content_filesize = entry.content_filesize
                return
