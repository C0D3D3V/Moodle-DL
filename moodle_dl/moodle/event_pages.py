"""The page of a calendar event, in the language of the user."""

from datetime import UTC, datetime, timedelta

from moodle_dl.language import N_, load_translations
from moodle_dl.moodle.moodle_constants import moodle_event_footer, moodle_event_header

_WEEKDAYS = (
    N_('Monday'),
    N_('Tuesday'),
    N_('Wednesday'),
    N_('Thursday'),
    N_('Friday'),
    N_('Saturday'),
    N_('Sunday'),
)
_MONTHS = (
    N_('January'),
    N_('February'),
    N_('March'),
    N_('April'),
    N_('May'),
    N_('June'),
    N_('July'),
    N_('August'),
    N_('September'),
    N_('October'),
    N_('November'),
    N_('December'),
)


class EventPageBuilder:
    def __init__(self, language: str):
        self._gettext = load_translations(language).gettext

    def build(self, name: str, start: datetime, end: datetime, description: str | None, modulename: str | None) -> str:
        times = [self._gettext('Start: {time}').format(time=self._format_time(start))]
        if _is_whole_day(start, end):
            times = [self._gettext('All day: {date}').format(date=self._format_date(start))]
        # datetime ignores the offset if both have the same tzinfo, which is wrong in the hour that the clock repeats.
        elif end.timestamp() != start.timestamp():
            times.append(self._gettext('End: {time}').format(time=self._format_time(end)))
        activity = None if modulename is None else self._gettext('Activity: {name}').format(name=modulename)
        return _join_page(self._gettext('Calendar event'), name, times, description, activity)

    def _format_time(self, time: datetime) -> str:
        return f'{self._format_date(time)}, {time:%H:%M} ({_describe_zone(time)})'

    def _format_date(self, time: datetime) -> str:
        return self._gettext('{weekday}, {day} {month} {year}').format(
            weekday=self._gettext(_WEEKDAYS[time.weekday()]),
            day=time.day,
            month=self._gettext(_MONTHS[time.month - 1]),
            year=time.year,
        )


def measure_event_page(name: str, start: int, end: int, description: str | None, modulename: str | None) -> int:
    """
    The size of an event in the database. It is the length of the page in the words of version 2.3.13 and not that of
    the saved page, because another size counts as a change. If you change the length of the header or footer, every
    saved event is reported again.
    @param start: Unix seconds, like end
    """
    times = [f'Start Time: {datetime.fromtimestamp(start, UTC).ctime()}']
    if end != start:
        times.append(f'End Time: {datetime.fromtimestamp(end, UTC).ctime()}')
    activity = None if modulename is None else f'Module Type: {modulename}'
    return len(_join_page('Calendar Event', name, times, description, activity))


def _join_page(title: str, name: str, times: list[str], description: str | None, activity: str | None) -> str:
    page = moodle_event_header.replace('{title}', title)
    page += f'<div class="event-title"><span class="icon">&#128197;</span>{name}</div>'
    for time in times:
        page += _build_attribute('&#9201;', time)
    if description is not None and description != '':
        page += _build_attribute('&#128196;', description)
    if activity is not None:
        page += _build_attribute('&#128218;', activity)
    return page + moodle_event_footer


def _build_attribute(icon: str, text: str) -> str:
    return f'<div class="attribute"><span class="icon">{icon}</span>{text}</div>'


def _is_whole_day(start: datetime, end: datetime) -> bool:
    # A day over the change of the clock has 23 or 25 hours, so the duration does not tell it.
    is_midnight = start.hour == start.minute == end.hour == end.minute == 0
    return is_midnight and end.date() - start.date() == timedelta(days=1)


def _describe_zone(time: datetime) -> str:
    "For example Europe/Berlin, UTC+2. An hour that the change of the clock repeats needs the offset."
    offset = _describe_offset(time)
    name = getattr(time.tzinfo, 'key', None)
    return offset if name in (None, offset) else f'{name}, {offset}'


def _describe_offset(time: datetime) -> str:
    minutes = round(time.utcoffset().total_seconds() / 60)
    if minutes == 0:
        return 'UTC'
    hours, rest = divmod(abs(minutes), 60)
    return f'UTC{"-" if minutes < 0 else "+"}{hours}' + (f':{rest:02d}' if rest else '')
