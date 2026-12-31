"""The time zone of the Moodle, so that events have the same time and name on every computer."""

import logging
from zoneinfo import ZoneInfo

from moodle_dl.moodle.moodle_constants import course_events_module_id
from moodle_dl.moodle.remembered_answers import RememberedAnswers
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError

NAME_OF_NOTE = 'time zone of the site'
_IS_NOT_SET = ('99', '')


async def fetch_site_time_zone(
    client: RequestHelper, moodle_version: int, remembered_answers: RememberedAnswers
) -> ZoneInfo | None:
    """
    @return: The last usable time zone that Moodle told, now or in an earlier sync. None if there is none, for example
        because Moodle only has an old offset like 5.5, or because this system has no time zone files.
    """
    note = await remembered_answers.load_note(course_events_module_id, NAME_OF_NOTE)
    known_name = (note or {}).get('name')
    name = await _fetch_name(client, moodle_version)
    time_zone = _load_time_zone(name)
    if time_zone is None:
        return _load_time_zone(known_name)
    if note is not None and name != known_name:
        await remembered_answers.save_note(course_events_module_id, NAME_OF_NOTE, {'name': name})
    return time_zone


async def _fetch_name(client: RequestHelper, moodle_version: int) -> object:
    if moodle_version < 2016120500:  # 3.2
        return None
    try:
        answer = await client.async_post('tool_mobile_get_config', {'section': 'locationsettings'})
    except (RequestRejectedError, ConnectionError) as err:
        logging.debug('Moodle does not tell its time zone: %s', err)
        return None
    settings = answer.get('settings') if isinstance(answer, dict) else None
    values = {
        str(setting.get('name')): setting.get('value')
        for setting in (settings if isinstance(settings, list) else [])
        if isinstance(setting, dict)
    }
    forced_name = values.get('forcetimezone')
    return values.get('timezone') if forced_name is None or str(forced_name) in _IS_NOT_SET else forced_name


def _load_time_zone(name: object) -> ZoneInfo | None:
    if not isinstance(name, str) or name in _IS_NOT_SET:
        return None
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        logging.debug('The time zone %.100r is not known here', name)
        return None
