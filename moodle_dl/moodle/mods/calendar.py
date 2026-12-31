import logging
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.event_addresses import build_event_address
from moodle_dl.moodle.event_pages import EventPageBuilder, measure_event_page
from moodle_dl.moodle.mods.common import MoodleMod
from moodle_dl.moodle.moodle_constants import course_events_module_id
from moodle_dl.moodle.site_time_zone import fetch_site_time_zone
from moodle_dl.types import SECTION_ID_OF_EVENTS, Course, File


class CalendarMod(MoodleMod):
    MOD_NAME = 'calendar'
    MOD_PLURAL_NAME = 'events'
    MOD_MIN_VERSION = 2013051400  # 2.5
    IS_ACTIVITY_TYPE = False
    READ_AFTER_CHANGE = 'calendars'

    def is_switched_on(self) -> bool:
        return self.config.get_download_calendars()

    @classmethod
    def download_condition(cls, config: ConfigHelper, file: File) -> bool:
        return config.get_download_calendars() or (not (file.module_modname.endswith(cls.MOD_NAME) and file.deleted))

    @classmethod
    def is_switched_off(cls, config: ConfigHelper, stored_file: File) -> bool:
        return not config.get_download_calendars() and cls._is_from_this_activity(stored_file)

    async def real_fetch_mod_entries(
        self, courses: list[Course], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:
        result = {}
        if not self.is_switched_on():
            return result

        last_timestamp = 0 if self.is_full_sync else self.get_last_timestamp(course_events_module_id)
        calendar_req_data = {
            'options': {'timestart': last_timestamp, 'userevents': 0},
            'events': self.get_data_for_mod_entries_endpoint(courses),
        }

        answer = await self.client.async_post('core_calendar_get_calendar_events', calendar_req_data)
        events = answer.get('events') if isinstance(answer, dict) else None
        if not isinstance(events, list):
            logging.warning('Moodle sent no list of the events of the calendar')
            events = []
        if not events:
            return result

        time_zone = await fetch_site_time_zone(self.client, self.version, self.remembered_answers)
        for course_id, event_files in self._build_event_files(events, time_zone).items():
            if course_id not in core_contents:
                core_contents[course_id] = []
            core_contents[course_id].append(
                {
                    'id': SECTION_ID_OF_EVENTS,
                    'name': 'Events',
                    'modules': [{'id': course_events_module_id, 'name': 'Events', 'modname': 'calendar'}],
                }
            )

            self.add_module(
                result,
                course_id,
                course_events_module_id,
                {
                    'id': course_events_module_id,
                    'name': 'Events',
                    'files': event_files,
                },
            )

        return result

    def _build_event_files(self, events: list[dict], time_zone: ZoneInfo | None) -> dict[int, list[dict]]:
        """
        @param time_zone: None for that of this computer
        @return: The files of each course, in the form that ResultBuilder expects
        """
        pages = EventPageBuilder(self.config.get_language())
        files_of_course = {}
        for event in events:
            try:
                event_file = self._build_event_file(event, pages, time_zone)
                files_of_course.setdefault(event.get('courseid', 0), []).append(event_file)
            except (AttributeError, TypeError, ValueError, OverflowError, OSError) as err:
                name = event.get('name') if isinstance(event, dict) else event
                logging.warning('Skipped the damaged event %.100r of the calendar: %r', name, err)
        return files_of_course

    def _build_event_file(self, event: dict, pages: EventPageBuilder, time_zone: ZoneInfo | None) -> dict:
        name = event.get('name', 'unnamed event')
        start = int(event.get('timestart', 0))
        end = start + int(event.get('timeduration') or 0)
        event_id = event.get('id')
        # The conversion from UTC also works on Windows for times near 1970.
        local_start, local_end = (datetime.fromtimestamp(time, UTC).astimezone(time_zone) for time in (start, end))
        description, modulename = event.get('description'), event.get('modulename')
        return {
            'filename': self.naming.to_valid_name(f'{local_start.strftime("%Y.%m.%d %H:%M")} {name}', is_file=False),
            'filepath': '/',
            'fileurl': build_event_address(self.client.moodle_url, start, event_id)
            if isinstance(event_id, int)
            else '',
            'html': pages.build(name, local_start, local_end, description, modulename),
            'type': 'html',
            'timemodified': int(event.get('timemodified') or 0),
            'filesize': measure_event_page(name, start, end, description, modulename),
            'no_search_for_urls': True,
        }
