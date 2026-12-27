"""Recognises a file of Moodle by its address, because its name and folder are not unique within an activity."""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit

_PLUGINFILE_PATH = re.compile(r'(?P<site_path>.*?)/(?:webservice/)?pluginfile\.php(?P<arguments>/.*)?', re.DOTALL)

# Here the number before the path is a revision that only prevents caching. Moodle ignores it (`*_pluginfile()` in
# mod/*/lib.php of 4.5), and the content of a page has another one than its list of files.
_FILE_AREAS_WITH_REVISION = frozenset(
    {('mod_page', 'content'), ('mod_resource', 'content'), ('mod_folder', 'content')},
)


@dataclass(frozen=True)
class PluginFile:
    "Equal for all addresses under which Moodle serves the same file."

    # Host and folder of the Moodle site, without the scheme
    site: str
    # <context id>/<component>/<file area>/[<item id>/]<path>, decoded. Unique within a site.
    path: str


def parse_pluginfile_url(url: str) -> PluginFile | None:
    "@return: None if the address does not belong to a file that Moodle stores."
    if 'pluginfile.php' not in url:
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
    if len(segments) > 4 and tuple(segments[1:3]) in _FILE_AREAS_WITH_REVISION:
        segments[3] = '0'
    return PluginFile(site=parts.netloc.lower() + match['site_path'], path='/'.join(segments))
