"""Finds the addresses of links, pictures and media in the tags of an HTML text."""

import html
import re
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser

_ADDRESS_ATTRIBUTES = frozenset({'src', 'href', 'poster', 'data', 'background'})
_ATTRIBUTE = re.compile(
    r"""(?<![^\s"'/])(?P<name>[^\s"'>/=]+)\s*=\s*"""
    r"""(?:"(?P<in_double_quotes>[^"]*)"|'(?P<in_single_quotes>[^']*)'|(?P<unquoted>[^\s"'>]+))"""
)


@dataclass(frozen=True)
class HtmlAddress:
    # Decoded, as a browser reads it
    value: str
    # Position of the encoded address in the text
    start: int
    end: int


def find_addresses(text: str) -> Iterator[HtmlAddress]:
    for tag_start, tag in _start_tags(text):
        for attribute in _ATTRIBUTE.finditer(tag):
            if attribute['name'].lower() in _ADDRESS_ATTRIBUTES:
                start, end = attribute.span(attribute.lastgroup)
                value = html.unescape(attribute[attribute.lastgroup]).strip()
                yield HtmlAddress(value, tag_start + start, tag_start + end)


class _StartTagParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags: list[tuple[int, int, str]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((*self.getpos(), self.get_starttag_text()))


def _start_tags(text: str) -> Iterator[tuple[int, str]]:
    "@return: Position and source of each start tag, without those in comments and scripts."
    parser = _StartTagParser()
    # Without close(), because an unfinished tag or comment at the end has no address.
    parser.feed(text)
    line_starts = [0, *(match.end() for match in re.finditer('\n', text))]
    for line, column, tag in parser.tags:
        yield line_starts[line - 1] + column, tag
