"""Asks Moodle which activities of a course changed. The question itself logs no view."""

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field

from moodle_dl.http_connections import gather_or_cancel
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError

FIRST_VERSION_WITH_UPDATES = 2016120500  # 3.2
# Each activity takes three of the input variables that PHP accepts per request (max_input_vars, 1000 by default).
MAX_ACTIVITIES_PER_REQUEST = 100


@dataclass
class ActivityUpdates:
    # What changed, by course module id. The names of the areas come from Moodle, for example "grades" or "pages".
    changed_areas: dict[int, set[str]] = field(default_factory=dict)
    # The course module ids of which Moodle can not say whether they changed.
    unknown: set[int] = field(default_factory=set)
    # When the server answered (Unix seconds of its own clock). None if it did not answer or does not say its time.
    server_time: int | None = None


async def fetch_activity_updates(
    client: RequestHelper, moodle_version: int, course_id: int, since_of_activity: Mapping[int, int]
) -> ActivityUpdates:
    """
    @param since_of_activity: By course module id, the time after which a change counts (Unix seconds of the server)
    @return: Activities without a change are in neither field. Without an answer, all of them are unknown.
    """
    updates = ActivityUpdates()
    if moodle_version < FIRST_VERSION_WITH_UPDATES:
        updates.unknown.update(since_of_activity)
        return updates

    activities = list(since_of_activity.items())
    await gather_or_cancel(
        *[
            _fetch_updates_of(client, course_id, dict(activities[start : start + MAX_ACTIVITIES_PER_REQUEST]), updates)
            for start in range(0, len(activities), MAX_ACTIVITIES_PER_REQUEST)
        ]
    )
    return updates


async def _fetch_updates_of(
    client: RequestHelper, course_id: int, since_of_activity: Mapping[int, int], updates: ActivityUpdates
) -> None:
    to_check = {
        str(position): {'contextlevel': 'module', 'id': module_id, 'since': since}
        for position, (module_id, since) in enumerate(since_of_activity.items())
    }
    try:
        answer, updates.server_time = await client.async_post_with_server_time(
            'core_course_check_updates', {'courseid': course_id, 'tocheck': to_check}
        )
    except (RequestRejectedError, ConnectionError) as err:
        logging.debug('The changes of course %d are unknown: %s', course_id, err)
        answer = None
    if not isinstance(answer, dict) or not isinstance(answer.get('instances'), list):
        updates.unknown.update(since_of_activity)
        return

    for warning in _dicts_in(answer.get('warnings')):
        if warning.get('itemid') in since_of_activity:
            updates.unknown.add(warning['itemid'])
    for instance in _dicts_in(answer['instances']):
        areas = {area['name'] for area in _dicts_in(instance.get('updates')) if isinstance(area.get('name'), str)}
        if areas and instance.get('id') in since_of_activity:
            updates.changed_areas[instance['id']] = areas


def _dicts_in(items: object) -> list[dict]:
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []
