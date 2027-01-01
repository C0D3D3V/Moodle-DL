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


def parse_contents_list(structure: object) -> list[ContentsEntry]:
    """
    @param structure: The `content` of the entry `structure` in the contents of the module
    @return: Empty if the module has no table of contents. Then Moodle sends null or false as JSON text.
    @raise MalformedAnswerError: The text can not be read, or it is nested too deep
    """
    try:
        return _parse_entries(replace_lone_surrogates(json.loads(structure)))
    except (TypeError, ValueError, RecursionError) as error:
        raise MalformedAnswerError(f'The table of contents can not be read: {error}') from None


def build_contents_list(entries: list[ContentsEntry], find_address: Callable[[str], str | None]) -> str:
    """
    Keep the layout: books have no hash, so each change of the length saves the table of contents of every book again.
    @param find_address: Gets the href of an entry. An entry without an address is shown without a link.
    """
    parts = ['<ol>\n']
    open_lists = [iter(entries)]
    while open_lists:
        entry = next(open_lists[-1], None)
        if entry is None:
            parts.append('</ol>')
            open_lists.pop()
            continue
        parts.append(f'<li>{_build_title(entry, find_address(entry.href))}</li>\n')
        if entry.subentries:
            parts.append('<ol>\n')
            open_lists.append(iter(entry.subentries))
    return ''.join(parts)


def _parse_entries(items: object) -> list[ContentsEntry]:
    if not isinstance(items, list):
        return []
    return [
        ContentsEntry(_text_of(item, 'title'), _text_of(item, 'href'), _parse_entries(item.get('subitems')))
        for item in items
        if isinstance(item, dict)
    ]


def _text_of(item: dict, key: str) -> str:
    value = item.get(key)
    return value if isinstance(value, str) else ''


def _build_title(entry: ContentsEntry, address: str | None) -> str:
    title = html.escape(entry.title or entry.href or 'untitled')
    if address is None:
        return title
    return f'<a title="{title}" href="{html.escape(address)}">{title}</a>'
