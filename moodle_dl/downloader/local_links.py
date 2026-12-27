"""Points the addresses in saved HTML and Markdown files to the downloaded copies, so that they show offline."""

import hashlib
import logging
import os
import re
import shutil
import sys
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from urllib.parse import quote, unquote, urljoin, urlsplit

from moodle_dl.database import SavedFile, StateRecorder, StoredMove
from moodle_dl.downloader.address_replacer import replace_addresses_in_html, replace_addresses_in_markdown
from moodle_dl.moodle.pluginfile import PluginFile, parse_pluginfile_url
from moodle_dl.utils import PathTools as PT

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
class _Moves:
    "The moves that the links of a document do not know yet."

    # From the path that the addresses in the document know to the current one
    new_paths: dict[str, str]
    old_paths: dict[str, str]


@dataclass(frozen=True)
class _Document:
    path: str
    # The path as the database has it
    saved_to: str
    moves: _Moves
    # Its relative addresses start here. It is another folder than that of path if the document was moved.
    old_folder: str
    # Moodle writes the addresses in book chapters relative to this URL, empty for all other documents.
    base_url: str


class _WriteProtectedError(Exception):
    pass


class LocalLinks:
    """
    Changes an address only if it is certain which local file it means, because the original address is lost then.
    It can run after every sync: it finds files that arrived later than the page that shows them, and documents saved
    by older versions.
    """

    def __init__(self, database: StateRecorder):
        self._database = database
        self._all_moves = database.get_moves_with_outdated_links()
        self._last_known_moves = database.get_last_moves_known_to_documents() if self._all_moves else {}
        self._moves_since: dict[int, _Moves] = {}
        self._copies: dict[PluginFile, list[str]] | None = None
        self._areas_of_copies: set[tuple[str, ...]] | None = None

    def update_documents(self) -> int:
        "@return: The number of changed documents."
        changed = 0
        documents = self._load_documents()
        outdated_documents = []
        for document in documents:
            try:
                changed += self._update(document)
            except _WriteProtectedError:
                logging.debug('%r is write protected and keeps its addresses', document.path)
                outdated_documents.append(document)
            except FileNotFoundError:
                logging.debug('%r is not there anymore', document.path)
            except (OSError, ValueError) as err:
                logging.warning('The addresses in %r could not be changed to local files: %s', document.path, err)
                outdated_documents.append(document)
        if self._all_moves and outdated_documents:
            self._store_that_others_are_current(outdated_documents, documents)
        elif self._all_moves:
            self._database.forget_moves_with_outdated_links()
        return changed

    def _store_that_others_are_current(self, outdated_documents: list[_Document], documents: list[_Document]) -> None:
        "They do not need to be parsed again while the moves are kept for the outdated ones."
        outdated_paths = {document.saved_to for document in outdated_documents}
        self._database.store_updated_links(
            [document.saved_to for document in documents if document.saved_to not in outdated_paths],
            self._all_moves[-1].move_id,
        )

    def _get_moves_since(self, last_known_move_id: int) -> _Moves:
        if last_known_move_id not in self._moves_since:
            new_paths = join_moves([move for move in self._all_moves if move.move_id > last_known_move_id])
            old_paths = {new_path: old_path for old_path, new_path in new_paths.items()}
            self._moves_since[last_known_move_id] = _Moves(new_paths, old_paths)
        return self._moves_since[last_known_move_id]

    def _load_documents(self) -> list[_Document]:
        documents = {}
        for row in self._database.get_saved_documents():
            base_url = ''
            if row.content_type == 'file':
                chapter = parse_pluginfile_url(row.content_fileurl)
                if chapter is None or not _BOOK_CHAPTER.fullmatch(chapter.path):
                    continue
                base_url = f'https://{chapter.site}/pluginfile.php/{chapter.path}'
            path = PT.absolute_path(row.saved_to)
            moves = self._get_moves_since(self._last_known_moves.get(row.saved_to, 0))
            old_folder = os.path.dirname(moves.old_paths.get(path, path))
            documents.setdefault(path, _Document(path, row.saved_to, moves, old_folder, base_url))
        return list(documents.values())

    def _update(self, document: _Document) -> bool:
        with open(_path_for_access(document.path), 'rb') as file:
            # Keeps the bytes of files that were saved with another encoding.
            text = file.read().decode('utf-8', errors='surrogateescape')

        may_change_relative_addresses = bool(document.base_url or document.moves.new_paths)
        if not may_change_relative_addresses and not self._may_name_a_copy(text):
            return False

        is_markdown = document.path.lower().endswith('.md')
        replace_addresses = replace_addresses_in_markdown if is_markdown else replace_addresses_in_html
        new_text = replace_addresses(text, lambda address: self._new_address(address, document))
        if new_text == text:
            return False
        if not os.access(_path_for_access(document.path), os.W_OK):
            raise _WriteProtectedError(document.path)
        with self._storing_that_links_are_current(document):
            _replace_content(_path_for_access(document.path), new_text.encode('utf-8', errors='surrogateescape'))
        return True

    def _storing_that_links_are_current(self, document: _Document) -> AbstractContextManager:
        "Stored with the page, because a second update could follow a move that the new addresses already know."
        if not self._all_moves:
            return nullcontext()
        return self._database.updating_links(document.saved_to, self._all_moves[-1].move_id)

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
            target = document.moves.new_paths.get(old_target, old_target)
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
            path = PT.absolute_path(row.saved_to)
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


def join_moves(moves: list[StoredMove]) -> dict[str, str]:
    """
    @param moves: Oldest first. A file can have moved several times, and another file can have taken an old path.
    @return: The current path of each file by its path before the first move
    """
    first_path_of: dict[str, str] = {}
    new_paths: dict[str, str] = {}
    for move in moves:
        old_path, new_path = PT.absolute_path(move.old_path), PT.absolute_path(move.new_path)
        if old_path not in first_path_of and old_path in new_paths:
            # This file came to the path after another one had left it, so no address in a document means it.
            continue
        first_path = first_path_of.pop(old_path, old_path)
        new_paths[first_path] = new_path
        first_path_of[new_path] = first_path
    return new_paths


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


def _path_for_access(absolute_path: str) -> str:
    "Without the prefix, Windows does not find files with a long path."
    if sys.platform == 'win32' and not absolute_path.startswith('\\\\'):
        return PT.LONG_PATH_PREFIX + absolute_path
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
            PT.flush_to_disk(file)
        shutil.copymode(path, temporary_path)
        os.utime(temporary_path, ns=(old.st_atime_ns, old.st_mtime_ns))
        os.replace(temporary_path, path)
    except BaseException:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)
        raise
