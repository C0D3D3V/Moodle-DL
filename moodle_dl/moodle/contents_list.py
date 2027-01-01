"""The table of contents that Moodle sends as JSON text for a book and for an IMS content package."""

import html
import json
from collections.abc import Callable
from dataclasses import dataclass

from moodle_dl.moodle.answer_fields import MalformedAnswerError
from moodle_dl.moodle.request_helper import replace_lone_surrogates


@dataclass(frozen=True)
class ContentsEntry:
    title: str
    # As Moodle sends it, empty for a heading
    href: str
    subentries: list['ContentsEntry']


def parse_contents_list(structure: object, missing_title: str = '', missing_href: str = '') -> list[ContentsEntry]:
    """
    @param structure: The `content` of the entry `structure` in the contents of the module
    @param missing_title, missing_href: Stand for a key that Moodle did not send. A text that is empty stays empty.
    @raise MalformedAnswerError: The text is no list of entries, or it is nested too deep
    """
    try:
        return _parse_entries(replace_lone_surrogates(json.loads(structure)), missing_title, missing_href)
    except (TypeError, ValueError, RecursionError) as error:
        raise MalformedAnswerError(f'The table of contents can not be read: {error}') from None


def build_contents_list(
    entries: list[ContentsEntry], find_address: Callable[[str], str | None], as_in_saved_books: bool = False
) -> str:
    """
    @param find_address: Gets the href of an entry. An entry without an address is shown without a link.
    @param as_in_saved_books: Books have no hash, so each change of the length would save the table of contents of every
        book again. Their lists are not inside the entry they belong to, which is no valid HTML. Their links have the
        title as tooltip, and an empty title stays empty.
    """
    parts = ['<ol>\n']
    open_lists = [(iter(entries), '</ol>')]
    while open_lists:
        unwritten_entries, end_of_list = open_lists[-1]
        entry = next(unwritten_entries, None)
        if entry is None:
            parts.append(end_of_list)
            open_lists.pop()
            continue
        parts.append(f'<li>{_build_title(entry, find_address(entry.href), as_in_saved_books)}')
        if not entry.subentries:
            parts.append('</li>\n')
            continue
        parts.append('</li>\n<ol>\n' if as_in_saved_books else '\n<ol>\n')
        open_lists.append((iter(entry.subentries), '</ol>' if as_in_saved_books else '</ol></li>\n'))
    return ''.join(parts)


def _parse_entries(items: object, missing_title: str, missing_href: str) -> list[ContentsEntry]:
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise TypeError('It is not a list of entries.')
    return [
        ContentsEntry(
            _text_of(item, 'title', missing_title),
            _text_of(item, 'href', missing_href),
            _parse_entries(item.get('subitems', []), missing_title, missing_href),
        )
        for item in items
    ]


def _text_of(item: dict, key: str, missing_text: str) -> str:
    value = item.get(key, missing_text)
    if not isinstance(value, str):
        raise TypeError(f'A {key} is not a text.')
    return value


def _build_title(entry: ContentsEntry, address: str | None, as_in_saved_books: bool) -> str:
    title = html.escape(entry.title if as_in_saved_books else entry.title or entry.href or 'untitled')
    if address is None:
        return title
    tooltip = f'title="{title}" ' if as_in_saved_books else ''
    return f'<a {tooltip}href="{html.escape(address)}">{title}</a>'
