"""
Watches the accessors of ConfigHelper: each key of config.json that the program uses in a test must be in the schema.
Unknown keys are only noted here, because the program would catch an error. The fixture unknown_config_keys names them.
"""

import functools
from collections.abc import Iterable
from typing import Any

from moodle_dl.config import ConfigHelper
from moodle_dl.config_kinds import Fields
from moodle_dl.config_schema import CHANNELS, CONFIG, COURSE_OPTIONS

unknown_keys: list[str] = []


def _note_unknown(keys: Iterable[str], known: Fields, place: str = '') -> None:
    unknown_keys.extend(f'{place}{key}' for key in keys if key not in known)


class _WatchedSettings(dict):
    "Like the dict it was made from, but notes each unknown key that somebody asks for"

    def __init__(self, settings: dict, known: Fields, place: str):
        super().__init__(settings)
        self._known = known
        self._place = place

    def __getitem__(self, key):
        _note_unknown([key], self._known, self._place)
        return super().__getitem__(key)

    def __contains__(self, key):
        _note_unknown([key], self._known, self._place)
        return super().__contains__(key)

    def get(self, key, default=None):
        _note_unknown([key], self._known, self._place)
        return super().get(key, default)

    def pop(self, key, *default):
        _note_unknown([key], self._known, self._place)
        return super().pop(key, *default)

    def setdefault(self, key, default=None):
        _note_unknown([key], self._known, self._place)
        return super().setdefault(key, default)


def _watch_course(options: Any) -> Any:
    return _WatchedSettings(options, COURSE_OPTIONS, 'a course: ') if isinstance(options, dict) else options


def _without_watch(value: Any) -> Any:
    return {key: _without_watch(entry) for key, entry in value.items()} if isinstance(value, dict) else value


def _wrap(name: str, before=None, after=None) -> None:
    original = getattr(ConfigHelper, name)

    @functools.wraps(original)
    def watched(config, *args, **kwargs):
        if before is not None:
            before(*args, **kwargs)
        result = original(config, *args, **kwargs)
        return result if after is None else after(result, *args, **kwargs)

    setattr(ConfigHelper, name, watched)


def watch_config_keys() -> None:
    def note_key(key, *_args, **_kwargs):
        _note_unknown([key], CONFIG)

    def note_course_options(course_id, changes, removed_keys=()):
        _note_unknown([*changes, *removed_keys], COURSE_OPTIONS, 'a course: ')

    def note_channel_options(channel, settings):
        _note_unknown(settings, CHANNELS[channel], f'{channel}: ')

    def watch_channel(settings, channel):
        return _WatchedSettings(settings, CHANNELS[channel], f'{channel}: ')

    get_properties = ConfigHelper.get_properties

    def note_and_get_properties(config, keys):
        keys = tuple(keys)
        _note_unknown(keys, CONFIG)
        return get_properties(config, keys)

    ConfigHelper.get_properties = note_and_get_properties
    change = ConfigHelper._change

    # set_property(), remove_property() and all other changes go through it. The program looks for secrets in everything
    # that it saves, and asks each object for the same keys.
    def note_and_change(config, values, *replaced_objects):
        _note_unknown(values, CONFIG)
        change(config, _without_watch(values), *replaced_objects)

    ConfigHelper._change = note_and_change
    for name, before in {
        'get_property': note_key,
        'get_property_or': note_key,
        'update_options_of_course': note_course_options,
        'update_notification_config': note_channel_options,
    }.items():
        _wrap(name, before=before)
    _wrap('get_options_of_course', after=lambda options, course_id: _watch_course(options))
    _wrap(
        'get_options_of_courses',
        after=lambda courses: {course_id: _watch_course(options) for course_id, options in courses.items()},
    )
    for name in ('get_notification_config', 'get_paused_notification_config'):
        _wrap(name, after=watch_channel)
