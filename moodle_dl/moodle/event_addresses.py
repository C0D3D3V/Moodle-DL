"""
The address of a calendar event on Moodle. It holds the start and the id, which are the same in every time zone, while
the file name holds the local time of the computer that saved the event. Entries of older versions have no address.
"""

from urllib.parse import parse_qs, urlsplit

from moodle_dl.types import File, MoodleURL

_FRAGMENT = 'event_'


def build_event_address(moodle_url: MoodleURL, start: int, event_id: int) -> str:
    return f'{moodle_url.url_for_links}calendar/view.php?view=day&time={start}#{_FRAGMENT}{event_id}'


def parse_event_address(event: File) -> tuple[int, int] | None:
    "@return: The start in Unix seconds and the id"
    try:
        parts = urlsplit(str(event.content_fileurl))
        return int(parse_qs(parts.query)['time'][0]), int(parts.fragment.removeprefix(_FRAGMENT))
    except (KeyError, ValueError):
        return None
