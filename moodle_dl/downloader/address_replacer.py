"""Finds the addresses of links and pictures in HTML and Markdown and replaces them. Everything else stays."""

import html
import re
from collections.abc import Callable, Iterator
from html.parser import HTMLParser

# Gets a decoded address and returns the new one, encoded with quote(), or None if the address must stay.
FindNewAddress = Callable[[str], str | None]

_ADDRESS_ATTRIBUTES = frozenset({'src', 'href', 'poster', 'data', 'background'})
_ATTRIBUTE = re.compile(
    r"""(?<![^\s"'/])(?P<name>[^\s"'>/=]+)\s*=\s*"""
    r"""(?:"(?P<in_double_quotes>[^"]*)"|'(?P<in_single_quotes>[^']*)'|(?P<unquoted>[^\s"'>]+))"""
)

# html2text escapes parentheses with a backslash. Older versions let it break a line after a hyphen of an address, and
# write <address> for a link whose text is the address.
_MARKDOWN_LINE_BREAK = re.compile(r'-\r?\n')
_MARKDOWN_ADDRESS = re.compile(
    r'`[^`\n]*`'
    r'|\]\((?!(?i:data:))(?P<link>(?:-\r?\n|\\.|[^\s()\\])+)'
    r'|<(?P<automatic_link>https?://(?:-\r?\n|[^\s<>])+)>'
)

_LIST_MARKER = re.compile(r'\s*(?:[*+-]|\d+\.)\s')


def replace_addresses_in_html(text: str, find_new_address: FindNewAddress) -> str:
    result = []
    position = 0
    for start, tag in _start_tags(text):
        for attribute in _ATTRIBUTE.finditer(tag):
            if attribute['name'].lower() not in _ADDRESS_ATTRIBUTES:
                continue
            value_start, value_end = attribute.span(attribute.lastgroup)
            address = find_new_address(html.unescape(attribute[attribute.lastgroup]).strip())
            if address is not None:
                result += [text[position : start + value_start], html.escape(address)]
                position = start + value_end
    return ''.join([*result, text[position:]])


class _StartTagParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags: list[tuple[int, int, str]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((*self.getpos(), self.get_starttag_text()))


def _start_tags(text: str) -> Iterator[tuple[int, str]]:
    "@return: Position and source of each start tag, without those in comments and scripts."
    parser = _StartTagParser()
    # Without close(), because an unfinished tag or comment at the end has no address to replace.
    parser.feed(text)
    line_starts = [0, *(match.end() for match in re.finditer('\n', text))]
    for line, column, tag in parser.tags:
        yield line_starts[line - 1] + column, tag


def replace_addresses_in_markdown(text: str, find_new_address: FindNewAddress) -> str:
    def replace(match: re.Match) -> str:
        if match['link'] is not None:
            address = find_new_address(re.sub(r'\\(.)', r'\1', _join_lines(match['link'])))
            return match[0] if address is None else f']({address}'
        if match['automatic_link'] is not None:
            written = _join_lines(match['automatic_link'])
            address = find_new_address(written)
            if address is not None:
                link_text = re.sub(r'([\[\]\\])', r'\\\1', written)
                return f'[{link_text}]({address})'
        return match[0]

    return ''.join(
        block if is_code else _MARKDOWN_ADDRESS.sub(replace, block) for is_code, block in _markdown_blocks(text)
    )


def _join_lines(address: str) -> str:
    return _MARKDOWN_LINE_BREAK.sub('-', address)


def _markdown_blocks(text: str) -> Iterator[tuple[bool, str]]:
    """
    Split the text into code blocks and everything else. Code is indented after an empty line. A nested list can look
    the same, so a line that starts like a list item begins no code block.
    """
    lines: list[str] = []
    is_code = False
    after_empty_line = True
    for line in text.splitlines(keepends=True):
        is_empty = line.strip() == ''
        is_indented = line.startswith(('    ', '\t'))
        starts_code = after_empty_line and _LIST_MARKER.match(line) is None
        line_is_code = is_code if is_empty else is_indented and (is_code or starts_code)
        if line_is_code != is_code:
            yield is_code, ''.join(lines)
            lines, is_code = [], line_is_code
        lines.append(line)
        after_empty_line = is_empty
    yield is_code, ''.join(lines)
