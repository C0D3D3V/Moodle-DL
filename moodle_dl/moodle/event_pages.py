"""Compares the saved page of an event with the one that Moodle-DL would write now."""

import re

from moodle_dl.types import File

_DATES = re.compile(r'(Start|End) Time: [^<]*')
_TAG = re.compile(r'<[^>]*>')
_BEGIN_OF_EVENT = '<div class="event-title">'


def load_page_without_dates(event: File) -> str | None:
    "@return: Older versions wrote the dates in the language of the system. None if there is no page to read"
    page = event.html_content
    if page is None:
        try:
            with open(event.saved_to, encoding='utf-8') as file:
                page = file.read()
        except (OSError, ValueError):
            return None
    _, begin, text = page.replace('\r\n', '\n').partition(_BEGIN_OF_EVENT)
    return _DATES.sub('', text) if begin else None


def load_words(event: File) -> str | None:
    "@return: The page without its links, because those of a saved page can lead to other saved files"
    page = load_page_without_dates(event)
    return None if page is None else _TAG.sub('', page)


def have_different_words(event: File, saved_event: File) -> bool:
    "@return: False if one of them has no page"
    words, saved_words = load_words(event), load_words(saved_event)
    return None not in (words, saved_words) and words != saved_words
