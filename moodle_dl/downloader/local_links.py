"""Points the addresses in saved HTML and Markdown files to the downloaded copies, so that they show offline."""

import hashlib
import logging
import os
import re
import shutil
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import quote, unquote, urljoin, urlsplit

from moodle_dl.database import SavedFile, StateRecorder
from moodle_dl.downloader.address_replacer import replace_addresses_in_html, replace_addresses_in_markdown
from moodle_dl.moodle.pluginfile import PluginFile, parse_pluginfile_url
from moodle_dl.types import MovedFile

# Files that Moodle lists for an activity. They are downloaded with the token. Everything else at the address of a
# file, like a link in a text or a URL activity, can be a shortcut or an error message of Moodle.
_LISTED_FILE_TYPES = frozenset(
    (
        'file assign_file book_file database_file database_introfile folder_file forum_file forum_introfile lesson_file'
        ' lesson_introfile page_file quiz_file quiz_introfile submission_file workshop_file workshop_introfile'
    ).split()
)
_MODULES_WITHOUT_LISTED_FILES = ('url', 'index_mod', 'cookie_mod')

# Context id, component and file area at the beginning of the path of a file
_FILE_AREA_IN_TEXT = re.compile(
    r'pluginfile\.php(?:/|\?file=(?:/|%2F))(\d+)(?:/|%2F)(\w+)(?:/|%2F)(\w+)', re.IGNORECASE
)

_BOOK_CHAPTER = re.compile(r'\d+/mod_book/chapter/\d+/index\.html')


@dataclass(frozen=True)
class _Document:
    path: str
    # Its relative addresses start here. It is another folder than that of path if the document was just moved.
    old_folder: str
    # Moodle writes the addresses in book chapters relative to this URL, empty for all other documents.
    base_url: str


class LocalLinks:
    """
    Changes an address only if it is certain which local file it means, because the original address is lost then.
    It can run after every sync: it finds files that arrived later than the page that shows them, and documents saved
    by older versions.
    """

    def __init__(self, database: StateRecorder, moved_files: Iterable[MovedFile]):
        "@param moved_files: The files that got another path since this sync"
        self._database = database
        self._moves = {move.file_id: move for move in moved_files}
        self._new_paths = {_absolute(move.old_path): _absolute(move.new_path) for move in self._moves.values()}
        self._copies: dict[PluginFile, list[str]] | None = None
        self._areas_of_copies: set[tuple[str, ...]] | None = None

    def update_documents(self) -> int:
        "@return: The number of changed documents."
        changed = 0
        for document in self._load_documents():
            try:
                changed += self._update(document)
            except FileNotFoundError:
                logging.debug('%r is not there anymore', document.path)
            except (OSError, ValueError) as err:
                logging.warning('The addresses in %r could not be changed to local files: %s', document.path, err)
        return changed

    def _load_documents(self) -> list[_Document]:
        documents = {}
        for row in self._database.get_saved_documents():
            base_url = ''
            if row.content_type == 'file':
                chapter = parse_pluginfile_url(row.content_fileurl)
                if chapter is None or not _BOOK_CHAPTER.fullmatch(chapter.path):
                    continue
                base_url = f'https://{chapter.site}/pluginfile.php/{chapter.path}'
            path = self._path_now(row)
            document = _Document(path, os.path.dirname(_absolute(row.saved_to)), base_url)
            if path not in documents or document.old_folder != os.path.dirname(path):
                documents[path] = document
        return list(documents.values())

    def _path_now(self, row: SavedFile) -> str:
        "The database does not know the new path of a file that was only moved."
        move = self._moves.get(row.file_id)
        return _absolute(move.new_path if move is not None and move.old_path == row.saved_to else row.saved_to)

    def _update(self, document: _Document) -> bool:
        with open(_path_for_access(document.path), 'rb') as file:
            # Keeps the bytes of files that were saved with another encoding.
            text = file.read().decode('utf-8', errors='surrogateescape')

        may_change_relative_addresses = bool(document.base_url or self._new_paths)
        if not may_change_relative_addresses and not self._may_name_a_copy(text):
            return False

        is_markdown = document.path.lower().endswith('.md')
        replace_addresses = replace_addresses_in_markdown if is_markdown else replace_addresses_in_html
        new_text = replace_addresses(text, lambda address: self._new_address(address, document))
        if new_text == text:
            return False
        if not os.access(_path_for_access(document.path), os.W_OK):
            logging.debug('%r is write protected and keeps its addresses', document.path)
            return False
        _replace_content(_path_for_access(document.path), new_text.encode('utf-8', errors='surrogateescape'))
        return True

    def _may_name_a_copy(self, text: str) -> bool:
        "Much faster than parsing the text, so a page whose addresses stay costs little in every sync."
        areas = _FILE_AREA_IN_TEXT.findall(text)
        if len(areas) != text.count('pluginfile.php'):
            return True
        return any(area in self._get_areas_of_copies() for area in set(areas))

    def _new_address(self, address: str, document: _Document) -> str | None:
        "@return: The address of the local copy as the document needs it, None if the address must stay."
        if address[:5].lower() == 'data:':
            return None
        try:
            parts = urlsplit(address)
            moodle_file = parse_pluginfile_url(urljoin(document.base_url, address))
        except ValueError:
            return None

        old_target = _relative_target(parts.scheme, parts.netloc, parts.path, document.old_folder)
        target = self._find_copy(moodle_file)
        if target is None and old_target is not None:
            target = self._new_paths.get(old_target, old_target)
        if target is None or not os.path.isfile(_path_for_access(target)):
            return None

        folder = os.path.dirname(document.path)
        if target == old_target and folder == document.old_folder:
            return None
        return _encoded_relative_address(target, folder, parts.fragment)

    def _find_copy(self, moodle_file: PluginFile | None) -> str | None:
        if moodle_file is None:
            return None
        paths = self._get_copies().get(moodle_file, [])
        return next((path for path in paths if os.path.isfile(_path_for_access(path))), None)

    def _get_copies(self) -> dict[PluginFile, list[str]]:
        if self._copies is None:
            self._copies = self._load_copies()
        return self._copies

    def _get_areas_of_copies(self) -> set[tuple[str, ...]]:
        if self._areas_of_copies is None:
            self._areas_of_copies = {tuple(moodle_file.path.split('/')[:3]) for moodle_file in self._get_copies()}
        return self._areas_of_copies

    def _load_copies(self) -> dict[PluginFile, list[str]]:
        paths_of_files: dict[PluginFile, list[str]] = {}
        contents_of_paths: dict[str, set] = {}
        for row in self._database.get_current_files():
            path = self._path_now(row)
            moodle_file = _listed_file(row)
            contents_of_paths.setdefault(path, set()).add(moodle_file or (row.content_type, row.content_fileurl))
            if moodle_file is not None:
                paths_of_files.setdefault(moodle_file, []).append(path)
        # A path can belong to several entries: the user removed a file and another one took its name, or the entries
        # were stored without a download. Then nothing tells which file is there.
        return {
            moodle_file: [path for path in paths if len(contents_of_paths[path]) == 1]
            for moodle_file, paths in paths_of_files.items()
        }


def _listed_file(row: SavedFile) -> PluginFile | None:
    if row.content_type not in _LISTED_FILE_TYPES or row.module_modname.startswith(_MODULES_WITHOUT_LISTED_FILES):
        return None
    return parse_pluginfile_url(row.content_fileurl)


def _relative_target(scheme: str, host: str, path: str, folder: str) -> str | None:
    "@return: The local path a relative address leads to, None for all other addresses."
    if scheme or host or path == '' or path.startswith('/'):
        return None
    return os.path.normpath(os.path.join(folder, unquote(path)))


def _encoded_relative_address(target: str, folder: str, fragment: str) -> str | None:
    try:
        relative_path = os.path.relpath(target, folder)
    except ValueError:
        # On Windows there is no relative path to another drive.
        return None
    address = quote(relative_path.replace(os.sep, '/'), errors='surrogateescape')
    if fragment:
        address += '#' + quote(fragment, safe='%=&,;:+/?@$*!', errors='surrogateescape')
    return address


_LONG_PATH_PREFIX = '\\\\?\\'


def _absolute(path: str) -> str:
    # The prefix is set only for runs with --max-path-length-workaround, but the database keeps the paths of all runs.
    return os.path.abspath(path.removeprefix(_LONG_PATH_PREFIX))


def _path_for_access(absolute_path: str) -> str:
    "Without the prefix, Windows does not find files with a long path."
    if sys.platform == 'win32' and not absolute_path.startswith('\\\\'):
        return _LONG_PATH_PREFIX + absolute_path
    return absolute_path


def _replace_content(path: str, content: bytes) -> None:
    "Replace the content atomically. Permissions and modification time stay, and a symbolic link stays a link."
    path = os.path.realpath(path)
    old = os.stat(path)
    # The name is the same in each run, so the file of an interrupted run does not stay.
    name = hashlib.sha1(os.fsencode(os.path.basename(path))).hexdigest()
    temporary_path = os.path.join(os.path.dirname(path), f'.moodle-dl-{name}.tmp')
    try:
        with open(temporary_path, 'wb') as file:
            file.write(content)
            file.flush()
            # Otherwise a power failure can leave an empty file.
            os.fsync(file.fileno())
        shutil.copymode(path, temporary_path)
        os.utime(temporary_path, ns=(old.st_atime_ns, old.st_mtime_ns))
        os.replace(temporary_path, path)
    except BaseException:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)
        raise
