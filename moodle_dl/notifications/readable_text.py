"""
Turns a saved Markdown or HTML text into plain text that reads well in a message. The texts come from a server, so the
time for every pattern here grows only linearly with the text.
"""

import re

import html2text

# Characters of a text that are read. A book of 100 pages has about as many.
LONGEST_TEXT = 300_000
_CHARACTERS_PER_STEP = 5000

# Only a bracket without a backslash starts or ends a name or an address. Both can contain pairs of brackets.
_NAME = r'(?<!\\)\[((?:\\.|\[[^\[\]]*\]|[^\[\]\\])*+)\]'
_ADDRESS = r'\(((?:\\.|\([^()]*\)|[^()\\])*+)\)'
_IMAGE = re.compile('!' + _NAME + _ADDRESS)
_LINK = re.compile(_NAME + _ADDRESS)
_BOLD = re.compile(r'(?<!\\)\*\*(?P<opens>(?=\S))?')
_ITALIC = re.compile(r'(?<![\w\\])_(?P<opens>(?=\S))|(?<=\S)_(?!\w)')
_ESCAPED = re.compile(r'\\([\\`*_{}\[\]()#+.!|>~-])')
_HEADING = re.compile(r'#{1,6}\s+')
_BULLET = re.compile(r'(\s*)[*+-]\s+')
# A line that starts something of its own: a list entry, a quote, a table, a heading or code
_NEW_BLOCK = re.compile(r'\s*(?:[*+-]\s|\d+[.\\]|>|\||#)|\s{4}')


def html_to_text(content: str) -> str:
    converter = html2text.HTML2Text(bodywidth=0)
    converter.use_automatic_links = False
    length = steps_done = 0
    for start in range(0, len(content), _CHARACTERS_PER_STEP):
        converter.feed(content[start : start + _CHARACTERS_PER_STEP])
        length += sum(map(len, converter.outtextlist[steps_done:]))
        steps_done = len(converter.outtextlist)
        # A few nested quotes can become a text that is a thousand times longer.
        if length > LONGEST_TEXT:
            break
    return markdown_to_text(converter.finish()[:LONGEST_TEXT])


def markdown_to_text(content: str) -> str:
    "The descriptions that Moodle-DL saves have at most 78 characters in a line, so the lines are joined again."
    # Parts of a line that are joined later
    lines: list[list[str]] = []
    can_continue = is_in_table = False
    for line in content.splitlines():
        text = line.strip()
        if not text or _is_rule(text):
            if lines and lines[-1]:
                lines.append([])
            can_continue = is_in_table = False
            continue
        if _is_line_of_table(text):
            is_in_table = True
            if lines and lines[-1]:
                lines[-1] = [_row_of_table(''.join(lines[-1]))]
            can_continue = False
            continue
        if is_in_table:
            lines.append([_row_of_table(text)])
            continue
        if can_continue and not _NEW_BLOCK.match(line):
            lines[-1].append(' ' + text)
        else:
            lines.append([line.rstrip()])
        # Two spaces at the end are a line break.
        can_continue = not line.endswith('  ')
    return '\n'.join(_without_markup(''.join(parts)) for parts in lines).strip()


def _is_rule(text: str) -> bool:
    return text.count('*') >= 3 and set(text) <= {'*', ' '}


def _is_line_of_table(text: str) -> bool:
    "The line of a table that follows its first row"
    return '---' in text and set(text) <= {'-', '|', ' '}


def _row_of_table(text: str) -> str:
    return ' | '.join(cell.strip() for cell in text.split('|')).strip(' |')


def _without_markup(line: str) -> str:
    line = _IMAGE.sub(r'\1', line)
    line = _LINK.sub(_link_as_text, line)
    line = _without_pairs(line, _BOLD)
    line = _without_pairs(line, _ITALIC)
    line = _HEADING.sub('', line, count=1) if _HEADING.match(line) else line
    line = _BULLET.sub(r'\1- ', line, count=1) if _BULLET.match(line) else line
    return _ESCAPED.sub(r'\1', line)


def _link_as_text(link: re.Match) -> str:
    # A title can follow the address.
    name, address = link[1].strip(), link[2].partition(' "')[0].strip(' <>').replace(' ', '%20')
    # Addresses of downloaded files are paths on the computer, which nobody can open in a message.
    if not address.startswith(('http://', 'https://')) or name == address:
        return name
    return f'{name} ({address})' if name else address


def _without_pairs(line: str, marker: re.Pattern) -> str:
    "Remove the markers around bold or italic words. A marker without a partner stays."
    parts = []
    end_of_last_part = 0
    opening = None
    for match in marker.finditer(line):
        follows_a_word = match.start() > 0 and not line[match.start() - 1].isspace()
        if opening is not None and follows_a_word and match.start() > opening.end():
            parts += [line[end_of_last_part : opening.start()], line[opening.end() : match.start()]]
            end_of_last_part = match.end()
            # html2text writes a space after the marker, also before a comma.
            if line[match.end() : match.end() + 1] == ' ' and line[match.end() + 1 : match.end() + 2] in tuple(
                '.,;:!?)'
            ):
                end_of_last_part += 1
            opening = None
        elif opening is None and match['opens'] is not None:
            opening = match
    return ''.join([*parts, line[end_of_last_part:]])
