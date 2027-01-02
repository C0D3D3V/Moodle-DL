"""Files that open the address of a link: for Windows (.url), macOS (.webloc) and Linux (.desktop)."""

import re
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
# Like the links in saved pages, and the files of a server
_ADDRESSES_TO_OPEN = re.compile(r' *(?:https?|ftps?|mailto|tel):', re.IGNORECASE)


def can_have_shortcut(address: str) -> bool:
    "Not for a file of the computer, a script, the address of another program, or a part of an address"
    return _ADDRESSES_TO_OPEN.match(_as_one_line(address)) is not None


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
    address = _CONTROL_SIGNS.sub(lambda sign: quote(sign[0]), address)
    # A browser takes the scheme of the page. In a shortcut it would be a path of the computer.
    return f'https:{address}' if address.startswith('//') else address


def _encode(link_type: str, address: str) -> str:
    address = _as_one_line(address)
    if link_type == 'webloc':
        return escape(address)
    if link_type == 'desktop':
        return address.replace('\\', '\\\\')
    return address
