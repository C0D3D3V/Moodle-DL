"""
After a Moodle has moved, its texts and links have the new address, and the archive has the old one. Here both are
compared as if the Moodle had stayed. The archive keeps what it has.
"""

from collections import defaultdict
from collections.abc import Collection, Container

from moodle_dl.database import StateRecorder
from moodle_dl.moodle.always_skip import always_skip_key, always_skip_key_without_type
from moodle_dl.moodle.moved_addresses import MovedAddresses
from moodle_dl.moodle.result_builder import ResultBuilder, shorten_link_name
from moodle_dl.types import HASH_OF_COMPLETE_HTML, Course, File


class _SavedTexts:
    "The texts of one kind in one activity"

    def __init__(self) -> None:
        self._entry_of_version: dict[tuple, File] = {}
        self._entry_of_hash: dict[str, File] = {}

    def add(self, entry: File) -> None:
        self._entry_of_version[entry.hash, entry.content_filesize] = entry
        if entry.hash not in (None, HASH_OF_COMPLETE_HTML):
            # Without the size, the hash of a page says only that nothing is missing.
            self._entry_of_hash[entry.hash] = entry

    def has(self, file: File) -> bool:
        return (file.hash, file.content_filesize) in self._entry_of_version

    def find(self, text_hash: str | None, size: int) -> File | None:
        return self._entry_of_version.get((text_hash, size)) or self._entry_of_hash.get(text_hash)


def use_saved_addresses(
    courses: list[Course],
    database: StateRecorder,
    moved_addresses: MovedAddresses,
    always_skip_files: Collection[str],
) -> list[tuple[File, str]]:
    """
    Give each listed text and link that only has another address of the Moodle the values that the archive has. Call it
    before anything compares the files.
    @param courses: What Moodle lists now
    @return: The links with a saved address, each with the one of today. Give it back to them after the comparison, so
        that nothing is ever asked for at the old address.
    """
    links = []
    if not moved_addresses.has_any:
        return links
    saved_files = defaultdict(list, {course.id: course.files for course in database.get_stored_files()})
    skipped_keys = set(always_skip_files)

    for course in courses:
        entries = saved_files[course.id]
        name_of_link = {entry.content_fileurl: entry.content_filename for entry in entries if _is_link(entry)}
        texts = defaultdict(_SavedTexts)
        for entry in entries:
            if _is_text(entry):
                texts[_key(entry)].add(entry)
        for file in course.files:
            if _is_link(file):
                address = file.content_fileurl
                _use_saved_link(course, file, name_of_link, skipped_keys, moved_addresses)
                if file.content_fileurl != address:
                    links.append((file, address))
            elif _is_text(file) and _key(file) in texts:
                _use_saved_text(file, texts[_key(file)], moved_addresses)
    return links


def _use_saved_link(
    course: Course,
    file: File,
    name_of_link: dict[str, str],
    skipped_keys: Container[str],
    moved_addresses: MovedAddresses,
) -> None:
    address, name = file.content_fileurl, file.content_filename
    if address in name_of_link:
        file.content_filename = name_of_link[address]
        return
    for other_address in moved_addresses.with_other_addresses(address):
        file.content_fileurl = other_address
        file.content_filename = name_of_link.get(other_address, shorten_link_name(other_address))
        if (
            other_address in name_of_link
            or always_skip_key(course.id, file) in skipped_keys
            or always_skip_key_without_type(course.id, file) in skipped_keys
        ):
            return
    file.content_fileurl, file.content_filename = address, name


def _use_saved_text(file: File, saved_texts: _SavedTexts, moved_addresses: MovedAddresses) -> None:
    if saved_texts.has(file):
        return
    text = str(file.text_content or file.html_content or '')
    is_measured = file.content_filesize == len(text)
    # A page without a hash is known by its size.
    hash_input = text if file.hash is None else str(file.hash_input or '')
    for other_input in moved_addresses.with_other_addresses(hash_input):
        size = file.content_filesize
        if is_measured and hash_input == text:
            size = len(other_input)
        entry = saved_texts.find(None if file.hash is None else ResultBuilder.hash_text(other_input), size)
        if entry is not None:
            file.hash = entry.hash
            file.content_filesize = entry.content_filesize
            return


def _is_link(file: File) -> bool:
    return file.content_type == 'description-url'


def _is_text(file: File) -> bool:
    return file.content_type in ('description', 'html')


def _key(file: File) -> tuple[str, str]:
    # str(), because Moodle can send values of any type
    return str(file.module_id), str(file.content_type)
