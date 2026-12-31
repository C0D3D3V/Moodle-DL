"""
Turns a saved description (Markdown) or page (HTML) into plain text for a message. The texts come from a server, so the
time for every pattern here grows only linearly with the text.

html2text writes the Markdown, and it does not mark which of its signs are from the text itself. So markup is only
removed where it has the exact form that html2text writes. Everything else stays, because `2**5` must not become `25`.
"""

import re

import html2text

from moodle_dl.downloader.address_replacer import is_list_item, split_into_code_and_text
from moodle_dl.moodle.unfinished_html import end_unfinished_markup

# Characters of a text that are read. A book of 100 pages has about as many.
LONGEST_TEXT = 300_000
# With the pictures that are written into addresses
_LONGEST_FILE = 20_000_000
_PICTURE_IN_ADDRESS = re.compile(r'\bdata:[\w/+.-]{1,50};base64,[A-Za-z0-9+/=%\r\n]{100,}+')
_CHARACTERS_PER_STEP = 1000
# html2text escapes a backslash only if it sees the sign behind it.
_END_OF_STEP = re.compile(r'[<\s]|\Z')

# Parts that stay as they are, until everything else is done
_KEPT = '\ue000{}\ue001'
_KEPT_NUMBER = re.compile('\ue000(\\d+)\ue001')
_SIGNS_OF_KEPT = str.maketrans('', '', '\ue000\ue001')
_CODE = re.compile(r'`[^`\n]+`')
_BARE_ADDRESS = re.compile(r'https?://[^\s<>]*[^\s<>*_.,;:!?)]')

# Only a bracket without a backslash starts or ends a name or an address. Both can contain pairs of brackets.
_NAME = r'(?<!\\)\[((?:\\.|\[[^\[\]]*\]|[^\[\]\\])*+)\]'
_ADDRESS = r'\(((?:\\.|\([^()]*\)|[^()\\])*+)\)'
_IMAGE = re.compile('!' + _NAME + _ADDRESS)
_LINK = re.compile(_NAME + _ADDRESS)
# Files that Moodle-DL saved, as address_replacer.py writes them, and addresses without a host
_PATH = re.compile(r'[^\s:]*[./][^\s:]*')
_ADDRESS_OF_PICTURE = re.compile(rf'https?://|data:|{_PATH.pattern}$')

# html2text writes a marker only between spaces, brackets or punctuation. Only bold letters inside of a word have none
# of them, and keep their markers.
_BEFORE_OPENING = r'\s(\[{"\'„“»«:;,|>\-'
_AFTER_CLOSING = r'\s)\]}(\[{.!?' + '\ue000'
_EMPHASIS = re.compile(
    rf'(?P<opens>(?<![^{_BEFORE_OPENING}_])\*\*(?=[^\s*)\].!?])|(?<![^{_BEFORE_OPENING}*])_(?=[^\s_)\].!?]))'
    rf'|(?<=[^\s*])\*\*(?![^{_AFTER_CLOSING}_])|(?<=[^\s_])_(?![^{_AFTER_CLOSING}*])'
)
_BOLD_BESIDE_BOLD = re.compile(r'(?<=[^\s*])\*{4}(?=[^\s*])')
# html2text writes a space after a closing marker, also before these signs.
_NEEDLESS_SPACE = re.compile(' (?=[,;:]|["\'“”«»](?!\\w))')

_ESCAPED = re.compile(r'\\([\\`*_{}\[\]()#+.!-])')
_HEADING = re.compile(r'^#{1,6} ')
_BULLET = re.compile(r'(\s+)\* ')
# textwrap breaks a line here. "Vor- und" has the same form, but there the space is from the text.
_BROKEN_AFTER_HYPHEN = re.compile(r'(?:[^\d\W]{2}|[^\d\W]-[^\d\W])-$')
_SECOND_HALF = re.compile(r'(?!(?:und|oder|bzw|sowie|bis|and|or|to)(?![\w-]))[^\d\W]-?[^\d\W]')
_NEW_BLOCK = re.compile(r'\s+(?:\*|\d+\.) |\s{4}')


def read_text(path: str, is_html: bool) -> tuple[str, bool]:
    "@return: The text, and whether something is missing at its end"
    with open(path, encoding='utf-8', errors='replace') as text_file:
        content = text_file.read(_LONGEST_FILE)
    content = _PICTURE_IN_ADDRESS.sub('data:', content)
    text, is_cut = (
        html_to_text(content[:LONGEST_TEXT]) if is_html else (markdown_to_text(content[:LONGEST_TEXT]), False)
    )
    return text, is_cut or len(content) > LONGEST_TEXT


def html_to_text(content: str) -> tuple[str, bool]:
    "@return: The text, and whether something is missing at its end"
    content = end_unfinished_markup(content)
    converter = html2text.HTML2Text(bodywidth=0)
    converter.use_automatic_links = False
    # Without its markers, all stars and underscores are from the page, and a step can end inside of a bold word.
    converter.ignore_emphasis = True
    length = steps_done = start = 0
    is_too_long = False
    while start < len(content):
        end = _END_OF_STEP.search(content, start + _CHARACTERS_PER_STEP).start()
        converter.feed(content[start:end])
        start = end
        length += sum(map(len, converter.outtextlist[steps_done:]))
        steps_done = len(converter.outtextlist)
        # A few nested quotes can become a text that is a thousand times longer.
        is_too_long = length > LONGEST_TEXT
        if is_too_long:
            break
    markdown = converter.finish()
    return markdown_to_text(markdown[:LONGEST_TEXT], has_emphasis=False), is_too_long


def markdown_to_text(content: str, has_emphasis: bool = True) -> str:
    content = _indent_first_line(content.translate(_SIGNS_OF_KEPT).strip('\n'))
    lines: list[str] = []
    for is_code, block in split_into_code_and_text(content):
        if is_code:
            lines += [line.rstrip().removeprefix('    ') for line in block.splitlines()]
        else:
            lines += [_without_markup(line, has_emphasis) for line in _join_lines(block)]
    text = '\n'.join(lines).strip()
    return re.sub('\n{3,}', '\n\n', text)


def _indent_first_line(content: str) -> str:
    "The first line of a saved description lost its spaces. Only lists and code are indented."
    first, _, rest = content.partition('\n')
    if is_list_item(first):
        return f'  {content}'
    second = rest.partition('\n')[0]
    is_code = first[:1].strip() and second.startswith('    ') and not is_list_item(second)
    return f'    {content}' if is_code else content


def _join_lines(block: str) -> list[str]:
    "The descriptions that Moodle-DL saves have at most 78 characters in a line, so the lines are joined again."
    # Parts that are joined later. Lines with a line break between them stay together, because they can share a marker.
    lines: list[list[str]] = []
    is_in_table = False
    follows_empty_line = True
    previous_line = ''
    for line in block.splitlines():
        text = line.strip()
        if line == '  ' and previous_line.endswith('  ') and lines and lines[-1] and not is_in_table:
            # A second line break, and not a new paragraph
            lines[-1].append('\n')
            continue
        if not text or text == '* * *':
            lines.append([])
            is_in_table = False
            follows_empty_line = True
            continue
        if _is_line_of_table(text):
            is_in_table = True
            if lines and lines[-1]:
                lines[-1] = [_row_of_table(''.join(lines[-1]))]
        elif is_in_table:
            lines.append([_row_of_table(text)])
        elif lines and lines[-1] and not _NEW_BLOCK.match(line) and not (line[0] == lines[-1][0][0] == '>'):
            lines[-1].append(_separator_between(previous_line, line) + line.strip())
        else:
            lines.append([_HEADING.sub('', line.rstrip(), count=1) if follows_empty_line else line.rstrip()])
        previous_line = line
        follows_empty_line = False
    return [''.join(parts) for parts in lines]


def _separator_between(line: str, next_line: str) -> str:
    if line.endswith('  '):
        return '\n'
    if _BROKEN_AFTER_HYPHEN.search(line) and (_SECOND_HALF.match(next_line) or '://' in line.rpartition(' ')[2]):
        return ''
    return ' '


def _is_line_of_table(text: str) -> bool:
    "The line of a table that follows its first row"
    return text.startswith('---') and set(text) <= {'-', '|'}


def _row_of_table(text: str) -> str:
    return ' | '.join(cell.strip() for cell in text.removesuffix('|').split('| ')).rstrip(' |')


def _without_markup(line: str, has_emphasis: bool) -> str:
    kept: list[str] = []

    def put_back(text: str) -> str:
        return _KEPT_NUMBER.sub(lambda number: kept[int(number[1])], text)

    def keep(text: str) -> str:
        # An address can contain something that looks like code.
        kept.append(put_back(text))
        return _KEPT.format(len(kept) - 1)

    def write_link(link: re.Match) -> str:
        # A title can follow the address.
        name, address = link[1].strip(), _ESCAPED.sub(r'\1', link[2].partition(' "')[0].strip(' <>'))
        if address.lower().startswith(('http://', 'https://', 'mailto:')):
            address = re.sub('^mailto:', '', address, flags=re.IGNORECASE).replace(' ', '%20')
            if _ESCAPED.sub(r'\1', name) in ('', address):
                return keep(address)
            return f'{name} ({keep(address)})'
        follows_a_name = link.start() > 0 and re.match(r'[\w\])]', link.string[link.start() - 1])
        # Nobody can open a path on the computer in a message.
        return name if _PATH.fullmatch(address) and not follows_a_name else link[0]

    line = _CODE.sub(lambda code: keep(code[0]), line)
    line = _IMAGE.sub(lambda image: image[1] if _ADDRESS_OF_PICTURE.match(image[2]) else image[0], line)
    line = _LINK.sub(write_link, line)
    line = _BARE_ADDRESS.sub(lambda address: keep(address[0]), line)
    if has_emphasis:
        line = _without_emphasis(_BOLD_BESIDE_BOLD.sub('', line))
    line = _BULLET.sub(r'\1- ', line, count=1) if _BULLET.match(line) else line
    return put_back(_ESCAPED.sub(r'\1', line))


def _without_emphasis(line: str) -> str:
    "Remove the markers around bold and italic words. A marker without a partner stays."
    opened: dict[str, re.Match] = {}
    needless: list[tuple[int, int]] = []
    for marker in _EMPHASIS.finditer(line):
        if marker['opens'] is not None:
            opened[marker[0]] = marker
        elif opening := opened.pop(marker[0], None):
            space = _NEEDLESS_SPACE.match(line, marker.end())
            needless += [opening.span(), (marker.start(), space.end() if space else marker.end())]
    parts = []
    position = 0
    for start, end in sorted(needless):
        parts.append(line[position:start])
        position = end
    return ''.join([*parts, line[position:]])
