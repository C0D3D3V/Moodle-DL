"Compares the saved page of an event with the one that Moodle-DL would write now."

import re

from moodle_dl.types import File

_BEGIN_OF_EVENT = '<div class="event-title">'
_DATES = re.compile(r'(Start|End) Time: [^<]*')
_TAG = re.compile(r'<[^>]*>')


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
