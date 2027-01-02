"""Files that open the address of a link: for Windows (.url), macOS (.webloc) and Linux (.desktop)."""

import re
from collections.abc import Mapping
from urllib.parse import quote, unquote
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

# A folder or file on a network drive, after each backslash became a slash. Some programs write file:////host/share.
_NETWORK_DRIVE = re.compile(
    r' *(?:smb://|file:(?:/{2}|/{4,5}))(?:[^/@]*@)?(?P<host>\w[\w.-]*)/+(?P<path>[^/].*)', re.IGNORECASE
)
_THIS_COMPUTER = re.compile(r'localhost(?:\..*)?|127\..*|0[\d.]*|[a-z]', re.IGNORECASE)
# A double click would start it. Windows leaves out dots and spaces at the end, and what follows ? or # in an address.
_PROGRAM = re.compile(
    r'\.(?:exe|com|bat|cmd|msi|msp|scr|pif|cpl|hta|ps1|vbs?|vbe|jse?|wsf|wsh|msc|reg|jar|chm|lnk|url|scf'
    r'|application|appref-ms|library-ms|search-ms|settingcontent-ms'
    r'|app|command|tool|terminal|workflow|pkg|scpt|webloc|inetloc|fileloc'
    r'|sh|bash|csh|py|pyw|pl|rb|run|appimage|desktop)[. ]*(?:$|[/?#:])',
    re.IGNORECASE,
)


def can_have_shortcut(address: str) -> bool:
    "Only for what a browser opens, and for what lies on a network drive and is no program"
    return _ADDRESSES_TO_OPEN.match(_as_one_line(address)) is not None or _find_on_network(address) is not None


def extensions_for(address: str, write_links: Mapping[str, bool]) -> list[str]:
    "@return: Those of all files that stand for the link. The database knows the last one."
    link_types = [link_type for link_type, is_wanted in write_links.items() if is_wanted]
    return link_types if can_have_shortcut(address) or not link_types else [TEXT_EXTENSION]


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


def _find_on_network(address: str) -> str | None:
    "@return: The address without its scheme"
    address = _as_one_line(address)
    if address.startswith('\\\\'):
        if '@' in address.split('\\')[2]:
            # It is no user here, but asks for the same place in another way, like host@SSL.
            return None
        address = f'smb:{address}'
    found = _NETWORK_DRIVE.fullmatch(address.replace('\\', '/'))
    if found is None or _THIS_COMPUTER.fullmatch(found['host']):
        return None
    path = unquote(found['path'])
    if _PROGRAM.search(path) or '\\' in path:
        return None
    return f'//{found["host"]}/{quote(path)}'


def _encode(link_type: str, address: str) -> str:
    place_on_network = _find_on_network(address)
    if place_on_network is not None:
        # Windows has no program for smb:, and the others take file: for a file of this computer.
        return f'{"file" if link_type == "url" else "smb"}:{place_on_network}'
    address = _as_one_line(address)
    if link_type == 'webloc':
        return escape(address)
    if link_type == 'desktop':
        return address.replace('\\', '\\\\')
    return address
