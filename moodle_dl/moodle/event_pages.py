"The page that is saved for an event of the calendar: how it is written, and how two of them are compared."

import re
from datetime import datetime

from moodle_dl.moodle.moodle_constants import moodle_event_footer, moodle_event_header
from moodle_dl.types import File

_CLOCK = '&#9201;'
_BEGIN_OF_EVENT = '<div class="event-title">'
_TAG = re.compile(r'<[^>]*>')


def build_event_page(name: str, start: int, end: int, description: str | None, modulename: str | None) -> str:
    "@param start: Unix seconds, like end"
    page = moodle_event_header + f'{_BEGIN_OF_EVENT}<span class="icon">&#128197;</span>{name}</div>'
    page += _build_attribute(_CLOCK, 'Start Time: ' + _format_date(start))
    if end != start:
        page += _build_attribute(_CLOCK, 'End Time: ' + _format_date(end))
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


# Only in the attributes with a clock, because a description can contain the same words.
_DATES = re.compile(re.escape(_build_attribute(_CLOCK, 'X')).replace('X', '(?:Start|End) Time: [^<]*'))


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
