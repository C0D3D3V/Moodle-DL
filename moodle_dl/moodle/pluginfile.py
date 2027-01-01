"""Recognises a file of Moodle by its address, because its name and folder are not unique within an activity."""

import re
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.types import MoodleURL

# The first folder after tokenpluginfile.php is the personal key of a user.
_PLUGINFILE_PATH = re.compile(
    r'(?P<site_path>.*?)/(?:(?:webservice/)?pluginfile\.php|tokenpluginfile\.php(?P<user_key>/[^/]*)?)'
    r'(?P<arguments>/.*)?',
    re.DOTALL,
)

_FILE_SCRIPT_OF_SITE = re.compile(r'(?:webservice/|token)?pluginfile\.php(?P<arguments>/.*)?$', re.DOTALL)

# A file that is shown or linked in a text of Moodle and that no activity lists.
EMBEDDED_FILE_TYPE = 'embedded_file'

# Files that are downloaded with the token. Everything else at the address of a file, like a link in a text or a URL
# activity, can be a shortcut or an error message of Moodle.
FILE_TYPES_OF_COPIES = (
    EMBEDDED_FILE_TYPE,
    'file',
    'assign_file',
    'book_file',
    'database_file',
    'database_introfile',
    'folder_file',
    'forum_file',
    'forum_introfile',
    'imscp_introfile',
    'lesson_file',
    'lesson_introfile',
    'page_file',
    'quiz_file',
    'quiz_introfile',
    'submission_file',
    'workshop_file',
    'workshop_introfile',
)
_MODULES_WITHOUT_COPIES = ('url', 'index_mod', 'cookie_mod')

# Here the number before the path is a revision that only prevents caching. Moodle ignores it (`*_pluginfile()` in
# mod/*/lib.php of 4.5), and the content of a page has another one than its list of files.
_FILE_AREAS_WITH_IGNORED_REVISION = frozenset(
    {('mod_page', 'content'), ('mod_resource', 'content'), ('mod_folder', 'content')},
)
# Here each revision can have another content, and Moodle only has the files of the current one.
_FILE_AREAS_WITH_CHECKED_REVISION = frozenset({('mod_imscp', 'content')})
_REVISION = re.compile(r'[0-9]{1,20}')


@dataclass(frozen=True)
class PluginFile:
    "Equal for all addresses under which Moodle serves the same file."

    # Host and folder of the Moodle site, without the scheme
    site: str
    # <context id>/<component>/<file area>/[<item id>/]<path>, decoded. Unique within a site.
    path: str

    def without_revision(self) -> 'PluginFile':
        return self._split_revision()[0]

    def is_at_least_as_new_as(self, address: 'PluginFile') -> bool:
        "Whether a copy of this file can stand for the address. Moodle does not have the older revisions anymore."
        file, revision = self._split_revision()
        file_of_address, revision_of_address = address._split_revision()
        return file == file_of_address and revision >= revision_of_address

    def _split_revision(self) -> tuple['PluginFile', int]:
        segments = self.path.split('/')
        if (
            len(segments) < 5
            or tuple(segments[1:3]) not in _FILE_AREAS_WITH_CHECKED_REVISION
            or not _REVISION.fullmatch(segments[3])
        ):
            return self, 0
        return PluginFile(self.site, '/'.join([*segments[:3], '0', *segments[4:]])), int(segments[3])


class FileEntry(Protocol):
    "What a file of a sync and an entry of the database have in common."

    content_fileurl: str
    content_type: str
    module_modname: str


def find_copied_file(entry: FileEntry) -> PluginFile | None:
    "@return: The file of Moodle whose content is downloaded for the entry, None if it is not certain."
    if entry.content_type not in FILE_TYPES_OF_COPIES or entry.module_modname.startswith(_MODULES_WITHOUT_COPIES):
        return None
    return parse_pluginfile_url(entry.content_fileurl)


def is_file_script(path_on_moodle: str | None) -> bool:
    "@param path_on_moodle: The path below the folder of the site, see find_path_on_moodle()"
    return path_on_moodle is not None and _FILE_SCRIPT_OF_SITE.match(path_on_moodle) is not None


def build_download_url(moodle_url: MoodleURL, address: str) -> str | None:
    """
    Only webservice/pluginfile.php accepts the token.
    @return: The address for a download with the token, None if the address is no file of this Moodle.
    """
    script = _FILE_SCRIPT_OF_SITE.match(find_path_on_moodle(address, moodle_url) or '')
    file = parse_pluginfile_url(address)
    # A client resolves dots, so the token could reach another application on the same host.
    if script is None or file is None or not {'.', '..'}.isdisjoint(file.path.split('/')):
        return None
    base = f'{moodle_url.url_for_links}webservice/pluginfile.php'
    if script['arguments'] is None:
        return f'{base}?{urlencode({"file": f"/{file.path}"})}'
    return f'{base}/{quote(file.path)}'


def parse_pluginfile_url(url: str) -> PluginFile | None:
    "@return: None if the address does not belong to a file that Moodle stores."
    if not isinstance(url, str) or 'pluginfile.php' not in url:
        return None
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
    if len(segments) > 4 and tuple(segments[1:3]) in _FILE_AREAS_WITH_IGNORED_REVISION:
        segments[3] = '0'
    return PluginFile(site=parts.netloc.lower() + match['site_path'], path='/'.join(segments))
