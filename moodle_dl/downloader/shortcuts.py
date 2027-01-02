"""Files that open the address of a link: for Windows (.url), macOS (.webloc) and Linux (.desktop)."""

import re
from collections.abc import Mapping
from urllib.parse import quote
from xml.sax.saxutils import escape

TEXT_EXTENSION = 'txt'

_TEMPLATES = {
    'url': '''\
[InternetShortcut]
URL=%(url)s
''',
    'webloc': '''\
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
\t<key>URL</key>
\t<string>%(url)s</string>
</dict>
</plist>
''',
    'desktop': '''\
[Desktop Entry]
Encoding=UTF-8
Name=%(name)s
Type=Link
URL=%(url)s
Icon=text-html
''',
}

# Everything that some program reads as the end of a line, and what XML does not allow
_CONTROL_SIGNS = re.compile('[\x00-\x1f\x7f-\x9f\u2028\u2029\ufffe\uffff]')
# Like _ADDRESSES_OF_LINKS in offline_page.py, but with FTP and without the parts of a page
_ADDRESSES_TO_OPEN = re.compile(r' *(?:https?|ftps?|mailto|tel):', re.IGNORECASE)

# An address of a network drive, after each backslash became a slash and each %20 a space. Some programs write file:////host/share.
_NETWORK_DRIVE = re.compile(
    r'(?:smb://|file:(?:/{2}|/{4,5}))(?P<host>[a-z0-9][a-z0-9._-]*)/+(?P<path>[^/?#%:][^?#%:]*)', re.IGNORECASE
)
_THIS_COMPUTER = re.compile(r'localhost(?:\..*)?|127\..*|0[\d.]*|[a-z]', re.IGNORECASE)
# Only what a double click shows or plays, and nothing that it starts, installs or mounts
_ENDINGS_TO_OPEN_ON_NETWORK = frozenset(
    ['pdf', 'txt', 'rtf', 'csv', 'epub', 'doc', 'docx', 'odt', 'ppt', 'pptx', 'odp', 'xls', 'xlsx', 'ods']
    + ['bmp', 'gif', 'jpeg', 'jpg', 'png', 'tif', 'tiff', 'webp']
    + ['aac', 'flac', 'm4a', 'mp3', 'oga', 'ogg', 'opus', 'wav', 'wma']
    + ['avi', 'm4v', 'mkv', 'mov', 'mp4', 'mpeg', 'mpg', 'ogv', 'webm', 'wmv']
)


def can_have_shortcut(link_type: str, address: str) -> bool:
    "Only for what a browser opens, and for a folder or a document with a plain address on a network drive"
    return (
        _ADDRESSES_TO_OPEN.match(_as_one_line(address)) is not None or _find_on_network(link_type, address) is not None
    )


def extensions_for(address: str, write_links: Mapping[str, bool]) -> list[str]:
    "@return: Those of all files that stand for the link. The database knows the last one."
    link_types = [link_type for link_type, is_wanted in write_links.items() if is_wanted]
    if all(can_have_shortcut(link_type, address) for link_type in link_types):
        return link_types
    return [TEXT_EXTENSION]


def build_shortcut(link_type: str, address: str, name: str) -> str:
    """
    @param link_type: The extension of the file
    @param name: Shown instead of the file name, only on Linux
    """
    return _TEMPLATES[link_type] % {'url': _encode(link_type, address), 'name': _CONTROL_SIGNS.sub(' ', name)}


def build_text_of_address(address: str) -> str:
    return f'{_as_one_line(address)}\n'


def is_shortcut_to(text: str, link_type: str, address: str) -> bool:
    "Also for one of an older version, which has the address as it is"
    template_line = next(line for line in _TEMPLATES[link_type].splitlines() if '%(url)s' in line)
    lines = _with_simple_line_ends(text)
    return any(
        _with_simple_line_ends(f'\n{template_line % {"url": written}}\n') in lines
        for written in (_encode(link_type, address), address)
    )


def _with_simple_line_ends(text: str) -> str:
    return re.sub(r'[\r\n]+', '\n', text)


def _as_one_line(address: str) -> str:
    address = _CONTROL_SIGNS.sub(lambda sign: quote(sign[0]), address.strip('\t\r\n'))
    # A browser takes the scheme of the page, which a shortcut does not have.
    return f'https:{address}' if address.startswith('//') else address


def _find_on_network(link_type: str, address: str) -> str | None:
    "@return: The address that the system of this kind of shortcut opens"
    address = _as_one_line(address).strip(' ')
    if address.startswith('\\\\'):
        address = f'smb:{address}'
    found = _NETWORK_DRIVE.fullmatch(address.replace('\\', '/').replace('%20', ' '))
    if found is None or _THIS_COMPUTER.fullmatch(found['host']):
        return None
    last_name = found['path'].rstrip('/').rpartition('/')[2]
    if not last_name.strip():
        # Windows can leave it out and open what stands before it.
        return None
    _name, dot, ending = last_name.rpartition('.')
    if dot and ending.lower() not in _ENDINGS_TO_OPEN_ON_NETWORK:
        return None
    place = f'//{found["host"]}/{found["path"]}'
    if link_type != 'url':
        # macOS and Linux take file: for a file of this computer.
        return f'smb:{quote(place)}'
    # Windows has no program for smb:, and can read the bytes of an encoded umlaut as two other signs.
    return f'file:{quote(place)}' if place.isascii() else None


def _encode(link_type: str, address: str) -> str:
    address_on_network = _find_on_network(link_type, address)
    if address_on_network is not None:
        return address_on_network
    address = _as_one_line(address)
    if link_type == 'webloc':
        return escape(address)
    if link_type == 'desktop':
        return address.replace('\\', '\\\\')
    return address
