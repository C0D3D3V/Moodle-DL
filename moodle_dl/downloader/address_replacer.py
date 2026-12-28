"""Finds the addresses of links and pictures in HTML and Markdown and replaces them. Everything else stays."""

import html
import re
from collections.abc import Callable, Iterator

from moodle_dl.moodle.html_addresses import find_addresses

# Gets a decoded address and returns the new one, encoded with quote(), or None if the address must stay.
FindNewAddress = Callable[[str], str | None]

# html2text escapes parentheses with a backslash. Older versions let it break a line after a hyphen of an address, and
# write <address> for a link whose text is the address.
_MARKDOWN_LINE_BREAK = re.compile(r'-\r?\n')
_MARKDOWN_ADDRESS = re.compile(
    r'`[^`\n]*`'
    r'|\]\((?!(?i:data:))(?P<link>(?:-\r?\n|\\.|[^\s()\\])+)'
    r'|<(?P<automatic_link>https?://(?:-\r?\n|[^\s<>])+)>'
)

# Only these are from html2text. A line of code can begin with a hyphen.
_LIST_MARKER = re.compile(r'\s*(?:\*|\d+\.)\s')


def replace_addresses_in_html(text: str, find_new_address: FindNewAddress) -> str:
    result = []
    position = 0
    for address in find_addresses(text):
        new_address = find_new_address(address.value)
        if new_address is not None:
            result += [text[position : address.start], html.escape(new_address)]
            position = address.end
    return ''.join([*result, text[position:]])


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
        block if is_code else _MARKDOWN_ADDRESS.sub(replace, block) for is_code, block in split_into_code_and_text(text)
    )


def _join_lines(address: str) -> str:
    return _MARKDOWN_LINE_BREAK.sub('-', address)


def is_list_item(line: str) -> bool:
    return _LIST_MARKER.match(line) is not None


def split_into_code_and_text(text: str) -> Iterator[tuple[bool, str]]:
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
        starts_code = after_empty_line and not is_list_item(line)
        line_is_code = is_code if is_empty else is_indented and (is_code or starts_code)
        if line_is_code != is_code:
            yield is_code, ''.join(lines)
            lines, is_code = [], line_is_code
        lines.append(line)
        after_empty_line = is_empty
    yield is_code, ''.join(lines)
