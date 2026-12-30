"The page that is saved for an event of the calendar: how it is written, and how two of them are compared."

import re
from datetime import datetime

from moodle_dl.moodle.moodle_constants import moodle_event_footer, moodle_event_header
from moodle_dl.types import File

_START = 'Start Time: '
_END = 'End Time: '
_BEGIN_OF_EVENT = '<div class="event-title">'
_DATES = re.compile(f'({_START}|{_END})[^<]*')
_TAG = re.compile(r'<[^>]*>')


def build_event_page(name: str, start: int, end: int, description: str | None, modulename: str | None) -> str:
    "@param start: Unix seconds, like end"
    page = moodle_event_header + f'{_BEGIN_OF_EVENT}<span class="icon">&#128197;</span>{name}</div>'
    page += _build_attribute('&#9201;', _START + _format_date(start))
    if end != start:
        page += _build_attribute('&#9201;', _END + _format_date(end))
    if description is not None and description != '':
        page += _build_attribute('&#128196;', description)
    if modulename is not None:
        page += _build_attribute('&#128218;', f'Module Type: {modulename}')
    return page + moodle_event_footer


def _format_date(timestamp: int) -> str:
    # The length of the page counts as its size, and ctime() has the same in every language and time zone.
    return datetime.fromtimestamp(timestamp).ctime()


def _build_attribute(icon: str, text: str) -> str:
    return f'<div class="attribute"><span class="icon">{icon}</span>{text}</div>'


class EventPages:
    "Compares the pages of saved events with those that Moodle-DL would write now. Reads each page once."

    def __init__(self):
        self._page_of: dict[File, str | None] = {}

    def load_without_dates(self, event: File) -> str | None:
        "@return: Older versions wrote the dates in the language of the system. None if there is no page to read"
        if event not in self._page_of:
            self._page_of[event] = _load_without_dates(event)
        return self._page_of[event]

    def load_words(self, event: File) -> str | None:
        "@return: The page without its links, because those of a saved page can lead to other saved files"
        page = self.load_without_dates(event)
        return None if page is None else _TAG.sub('', page)

    def have_different_words(self, event: File, saved_event: File) -> bool:
        "@return: False if one of them has no page"
        words, saved_words = self.load_words(event), self.load_words(saved_event)
        return None not in (words, saved_words) and words != saved_words


def _load_without_dates(event: File) -> str | None:
    page = event.html_content
    if page is None:
        try:
            with open(event.saved_to, encoding='utf-8') as file:
                page = file.read()
        except (OSError, ValueError, TypeError):
            return None
    _, begin, text = page.replace('\r\n', '\n').partition(_BEGIN_OF_EVENT)
    return _DATES.sub('', text) if begin else None
