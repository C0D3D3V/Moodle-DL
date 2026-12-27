"""Points the addresses in saved HTML and Markdown files to the downloaded copies, so that they show offline."""

import html
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

from moodle_dl.database import StateRecorder
from moodle_dl.utils import LINK_TEMPLATES

_PLUGINFILE_PATH = re.compile(r'(?P<site_path>.*?)/(?:webservice/)?pluginfile\.php(?P<arguments>/.*)?')

# Here the number before the path is a revision that only prevents caching. Moodle ignores it (`*_pluginfile()` in
# mod/*/lib.php of 4.5), and the content of a page has another one than its list of files.
_FILE_AREAS_WITH_REVISION = frozenset(
    {('mod_page', 'content'), ('mod_resource', 'content'), ('mod_folder', 'content')},
)

_HTML_ADDRESS = re.compile(
    r"""(?<![\w:-])(?:src|href|poster|data|background)\s*=\s*"""
    r"""(?:"(?P<in_double_quotes>[^"]*)"|'(?P<in_single_quotes>[^']*)'|(?P<unquoted>[^\s"'>]+))""",
    re.IGNORECASE,
)

# html2text escapes parentheses with a backslash. Older versions let it break a line after a hyphen of an address.
_MARKDOWN_LINE_BREAK = re.compile(r'-\r?\n')
_MARKDOWN_ADDRESS = re.compile(r'\]\((?P<address>(?:-\r?\n|\\.|[^\s()\\])+)')

_SHORTCUT_EXTENSIONS = tuple(f'.{link_type}' for link_type in LINK_TEMPLATES)


def pluginfile_key(url: str) -> str | None:
    """
    @return: The same key for every URL under which Moodle serves the same file, None if the URL serves no stored file.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    match = _PLUGINFILE_PATH.fullmatch(parts.path)
    if not parts.netloc or match is None:
        return None

    # Sites without "slash arguments" pass the path as a parameter.
    path = unquote(match['arguments']) if match['arguments'] else parse_qs(parts.query).get('file', [''])[0]
    segments = path.strip('/').split('/')
    if len(segments) < 4:
        return None
    if len(segments) > 4 and tuple(segments[1:3]) in _FILE_AREAS_WITH_REVISION:
        segments[3] = '0'
    return f'{parts.netloc.lower()}{match["site_path"]}/{"/".join(segments)}'


@dataclass(frozen=True)
class _Document:
    path: str
    # The folder its relative addresses refer to. Another one than that of path if the document was just moved.
    folder_of_addresses: str
    # Moodle writes the addresses in book chapters relative to this URL, empty for all other documents.
    base_url: str


class LocalLinks:
    """
    Changes only addresses whose local copy exists. It can run after every sync: it finds files that arrived later than
    the page that shows them, and documents saved by older versions.
    """

    def __init__(self, database: StateRecorder, moved_paths: dict[str, str]):
        """
        @param moved_paths: The new path of each file that has another path since this sync, by its old path
        """
        self._database = database
        self._moved_paths = {_absolute(old): _absolute(new) for old, new in moved_paths.items()}
        self._copies: dict[str, list[str]] | None = None

    def update_documents(self) -> int:
        "@return: The number of changed documents."
        changed = 0
        for document in self._load_documents():
            try:
                changed += self._update(document)
            except FileNotFoundError:
                # The user may have removed it.
                continue
            except (OSError, ValueError) as err:
                logging.warning('The addresses in %r could not be changed to local files: %s', document.path, err)
        return changed

    def _load_documents(self) -> list[_Document]:
        documents = {}
        for saved_to, base_url in self._database.get_saved_documents():
            old_path = _absolute(saved_to)
            path = self._moved_paths.get(old_path, old_path)
            if path != old_path or path not in documents:
                documents[path] = _Document(path, os.path.dirname(old_path), base_url)
        return list(documents.values())

    def _update(self, document: _Document) -> bool:
        with open(document.path, 'rb') as file:
            text = file.read().decode('utf-8')

        may_have_moved_targets = bool(self._moved_paths)
        if 'pluginfile.php' not in text and not document.base_url and not may_have_moved_targets:
            return False

        if document.path.lower().endswith('.md'):
            new_text = _MARKDOWN_ADDRESS.sub(lambda match: self._replace_in_markdown(match, document), text)
        else:
            new_text = _HTML_ADDRESS.sub(lambda match: self._replace_in_html(match, document), text)

        if new_text == text:
            return False
        _replace_content(document.path, new_text.encode('utf-8'))
        return True

    def _replace_in_html(self, match: re.Match, document: _Document) -> str:
        address = self._local_address(html.unescape(match[match.lastgroup]).strip(), document)
        return match[0] if address is None else _replace_group(match, match.lastgroup, html.escape(address))

    def _replace_in_markdown(self, match: re.Match, document: _Document) -> str:
        written = _MARKDOWN_LINE_BREAK.sub('-', match['address'])
        address = self._local_address(re.sub(r'\\(.)', r'\1', written), document)
        return match[0] if address is None else _replace_group(match, 'address', address)

    def _local_address(self, address: str, document: _Document) -> str | None:
        "@return: The encoded address of the local copy, relative to the document. None if the address must stay."
        if address[:5].lower() == 'data:':
            return None
        try:
            parts = urlsplit(address)
            key = pluginfile_key(urljoin(document.base_url, address))
        except ValueError:
            return None

        is_relative = not parts.scheme and not parts.netloc and parts.path != '' and not parts.path.startswith('/')
        old_target = None
        if is_relative:
            old_target = os.path.normpath(os.path.join(document.folder_of_addresses, unquote(parts.path)))

        target = self._find_copy(key)
        if target is None and old_target is not None:
            target = self._moved_paths.get(old_target, old_target)
        if target is None or not os.path.isfile(target):
            return None

        folder = os.path.dirname(document.path)
        if target == old_target and folder == document.folder_of_addresses:
            return None
        try:
            relative_path = os.path.relpath(target, folder)
        except ValueError:
            # On Windows there is no relative path to another drive.
            return None
        # The result needs no escaping in Markdown.
        fragment = '#' + quote(parts.fragment, safe='%=&,;:+/?@$*!') if parts.fragment else ''
        return quote(relative_path.replace(os.sep, '/')) + fragment

    def _find_copy(self, key: str | None) -> str | None:
        if key is None:
            return None
        if self._copies is None:
            self._copies = self._load_copies()
        return next((path for path in self._copies.get(key, []) if os.path.isfile(path)), None)

    def _load_copies(self) -> dict[str, list[str]]:
        copies: dict[str, list[str]] = {}
        for url, saved_to in self._database.get_downloaded_moodle_files():
            key = pluginfile_key(url)
            if key is not None and not saved_to.lower().endswith(_SHORTCUT_EXTENSIONS):
                path = _absolute(saved_to)
                # The database does not know the new path if the file was only moved.
                copies.setdefault(key, []).append(self._moved_paths.get(path, path))
        return copies


def _replace_group(match: re.Match, group: str, replacement: str) -> str:
    start, end = (position - match.start() for position in match.span(group))
    return match[0][:start] + replacement + match[0][end:]


def _absolute(path: str) -> str:
    # The prefix is set only for runs with --max-path-length-workaround, but the database keeps the paths of all runs.
    return os.path.abspath(path.removeprefix('\\\\?\\'))


def _replace_content(path: str, content: bytes) -> None:
    "Replace the content atomically. Permissions and modification time stay, and a link still leads to the file."
    path = os.path.realpath(path)
    old = os.stat(path)
    descriptor, temporary_path = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.moodle-dl-')
    try:
        with os.fdopen(descriptor, 'wb') as file:
            file.write(content)
        shutil.copymode(path, temporary_path)
        os.utime(temporary_path, ns=(old.st_atime_ns, old.st_mtime_ns))
        os.replace(temporary_path, path)
    except BaseException:
        os.unlink(temporary_path)
        raise
