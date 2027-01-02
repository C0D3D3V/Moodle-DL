"""
Pages of quizzes and lessons as the versions 2.2.0.2 to 2.3.13 saved them. What stands before and after their content is
always the same text, which loads scripts, styles and fonts from other servers when somebody opens the page.
"""

import hashlib
import os
import posixpath
import re
from collections.abc import Mapping
from enum import Enum, auto
from html.parser import HTMLParser
from pathlib import Path, PurePath
from types import MappingProxyType
from urllib.parse import SplitResult, unquote, urlsplit

from moodle_dl.moodle.offline_page import (
    TAGS_WITH_A_WINDOW,
    as_browsers_read,
    build_frame_of_page,
    build_link,
    has_visible_sign,
)
from moodle_dl.moodle.unfinished_html import end_unfinished_markup

# The SHA-256 of each text by its length in bytes. On Windows they were saved with \r\n. The texts themselves are in
# tests/fixtures/old_pages.
_BEGINNINGS: Mapping[int, str] = MappingProxyType(
    {
        # Until 2.3.6
        16862: 'bf98fdf7d07bbe1731ea079d471ae6b13ce592a7e6e163b62fa1bbb9019a2e79',
        16918: '34e388db6f022b70ed2f582d55b9cad625a5495389f15958ee4387177e361318',
        # From 2.3.7 on
        17301: 'eba69ca94822e80de797d20f151caf331591ff65e5ab1d429d7c0c1863fc8187',
        17366: '1fd77d2539b3e2c2f2fa2d203bc8c1902738745670c39f4cab8cf3b7e8d30141',
    }
)
_ENDS: Mapping[int, str] = MappingProxyType(
    {
        12219: '73d38200a468b92180ce416b306c1929cc3c95a2fb62e790d53ea0fb51142198',
        12398: 'd0599fb425cd59415e97c6cd95269c7494a66a211830c9dd6a060ec23fe8d95e',
    }
)
# The addresses of scripts and a name in both beginnings. No text of a teacher has them.
_TRACES = (b'moodle.ruhr-uni-bochum.de/lib/javascript.php/1633802793/', b'"sesskey": "roflAffe"')
# Longer than the beginning and the end, so that a text that somebody has added there does not hide the traces
_LENGTH_OF_AN_EDGE = 65536

_CONTROL_SIGN = re.compile(r'[\x00-\x1f\x7f-\x9f]')
# A browser on Windows goes to this drive, also if the sign stands in the middle of an address.
_DRIVE = re.compile(r'[A-Za-z][:|]')


class PageKind(Enum):
    OLD = auto()
    # Somebody has changed its beginning or its end, so nobody knows what belongs to its content.
    OLD_AND_CHANGED = auto()
    OTHER = auto()


def read_kind_of_page(path: str | Path) -> PageKind:
    "@raise OSError: The page can not be read"
    with open(path, 'rb') as page:
        beginning = page.read(_LENGTH_OF_AN_EDGE)
        size = page.seek(0, os.SEEK_END)
        page.seek(max(0, size - _LENGTH_OF_AN_EDGE))
        end = page.read()
    if _find_borders(beginning, end) is not None:
        return PageKind.OLD
    if any(trace in edge for trace in _TRACES for edge in (beginning, end)):
        return PageKind.OLD_AND_CHANGED
    return PageKind.OTHER


def clean_page(page: bytes, path_in_archive: PurePath) -> bytes:
    """
    Every byte of the content stays. The policy of the page then stops its scripts, styles from elsewhere and embedded
    pages and files, so links to these stand below it.
    @param path_in_archive: Gives the title, and how far a link can go up without leaving the folder of the downloads
    @raise ValueError: It is no page of the kind PageKind.OLD
    """
    borders = _find_borders(page, page)
    if borders is None:
        raise ValueError('page must have the beginning and the end of an old page')
    length_of_beginning, length_of_end = borders
    content = page[length_of_beginning : len(page) - length_of_end]
    beginning, end = build_frame_of_page(path_in_archive.stem)
    links = ''.join(f'\n<p>{link}</p>' for link in _build_links_to_embedded(content, path_in_archive.parts[:-1]))
    new_beginning, new_end = beginning.encode(errors='replace'), f'{links}{end}'.encode(errors='replace')
    if b'\r\n' in page[:length_of_beginning]:
        new_beginning, new_end = new_beginning.replace(b'\n', b'\r\n'), new_end.replace(b'\n', b'\r\n')
    return new_beginning + content + new_end


def _find_borders(beginning: bytes, end: bytes) -> tuple[int, int] | None:
    "@return: The lengths of the known beginning and of the known end, None if one of them is not there"
    length_of_beginning = next((size for size in _BEGINNINGS if _hash(beginning[:size]) == _BEGINNINGS[size]), None)
    length_of_end = next((size for size in _ENDS if _hash(end[-size:]) == _ENDS[size]), None)
    if length_of_beginning is None or length_of_end is None:
        return None
    return length_of_beginning, length_of_end


def _hash(text: bytes) -> str:
    return hashlib.sha256(text).hexdigest()


class _EmbeddedFinder(HTMLParser):
    def __init__(self, folders: tuple[str, ...]) -> None:
        super().__init__()
        self._folders = folders
        # By the address, because <object> often holds an <embed> with the same one
        self.links_to_websites: dict[str, str] = {}
        self.links_to_files: dict[str, str] = {}
        self.has_other_base = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Of two attributes with the same name, a browser reads the first.
        attributes = {name: value or '' for name, value in reversed(attrs)}
        self.has_other_base |= tag == 'base' and 'href' in attributes
        if tag not in TAGS_WITH_A_WINDOW:
            return
        address = as_browsers_read(attributes.get(TAGS_WITH_A_WINDOW[tag], ''))
        title = attributes.get('title', '')
        if address.startswith('//'):
            address = f'https:{address}'
        try:
            parts = urlsplit(address)
        except ValueError:
            # Nobody can open it, for example https://[LINK]/
            return
        if parts.scheme in ('http', 'https') and parts.netloc and not _CONTROL_SIGN.search(address):
            self.links_to_websites.setdefault(address, build_link(address, title))
        elif name := _find_name_of_file(parts, self._folders):
            self.links_to_files.setdefault(address, build_link(address, title if has_visible_sign(title) else name))


def _build_links_to_embedded(content: bytes, folders: tuple[str, ...]) -> list[str]:
    finder = _EmbeddedFinder(folders)
    finder.feed(end_unfinished_markup(content.decode(errors='replace')))
    # With <base>, a relative address can lead out of the archive. Firefox does not stop it in a file on the disk.
    links_to_files = {} if finder.has_other_base else finder.links_to_files
    return [*finder.links_to_websites.values(), *links_to_files.values()]


def _find_name_of_file(address: SplitResult, folders: tuple[str, ...]) -> str | None:
    """
    @param folders: The way from the folder of the downloads to the page
    @return: None if the address is not relative, leads to no file, or can lead out of the folder of the downloads
    """
    if address.scheme or address.netloc or address.path.startswith('/'):
        return None
    steps = [unquote(step) for step in address.path.split('/')]
    # Programs do not agree whether an encoded slash separates folders.
    if any(re.search(r'[/\\]', step) or _CONTROL_SIGN.search(step) or _DRIVE.fullmatch(step) for step in steps):
        return None
    first_step = posixpath.normpath('/'.join([*folders, *steps])).partition('/')[0]
    return steps[-1] if first_step != '..' and steps[-1] not in ('', '.', '..') else None
