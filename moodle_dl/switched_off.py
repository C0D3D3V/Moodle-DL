"""
What is off since a damaged config.json was replaced. config.json keeps a note of it, so that the user learns it also
after a restart. The note is no permission: only the message about it reads it.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from moodle_dl.config_kinds import Risk
from moodle_dl.config_schema import CONFIG, COURSE_OPTIONS, keys_of_permissions
from moodle_dl.moodle.login_guard import NoServerError, read_unencrypted_server

KEY_OF_THE_NOTE = 'switched_off_after_damage'
SERVERS = 'send_token_unencrypted_to'
OPEN_ATTEMPTS = 'download_open_quiz_attempts'
ALL_LESSON_PAGES = 'download_all_lesson_pages'
COMMAND = 'post_sync_command'

# For these, every value that is not empty counts as true.
_LOOSELY_READ_OPTIONS = ('download_submissions', 'download_lessons')
_NAME_OF_A_COPY = re.compile(r'config\.json\.broken[0-9]{0,9}')
_LONGEST_SERVER = 300
_LONGEST_ID = 18


@dataclass(frozen=True)
class SwitchedOff:
    # Keys of config.json
    options: tuple[str, ...] = ()
    # The ids of the courses with an own option that is off now, by the key of this option. No entry is empty.
    courses: Mapping[str, tuple[int, ...]] = field(default_factory=dict)
    servers: tuple[str, ...] = ()
    # The name of the damaged file beside config.json, or empty
    copy: str = ''
    # A run on the command line has said it. The window does not count that.
    is_told_by_a_run: bool = False

    @property
    def views(self) -> tuple[str, ...]:
        views = keys_of_permissions(CONFIG, Risk.SEEN_BY_TEACHERS)
        return tuple(key for key in self.options if key in views)

    @property
    def views_of_courses(self) -> dict[str, tuple[int, ...]]:
        views = keys_of_permissions(COURSE_OPTIONS, Risk.SEEN_BY_TEACHERS)
        return {key: ids for key, ids in self.courses.items() if key in views}

    @property
    def weaker_checks(self) -> tuple[str, ...]:
        checks = keys_of_permissions(CONFIG, Risk.WEAKER_CHECK)
        return tuple(key for key in self.options if key in checks)

    @property
    def choices_of_content(self) -> tuple[str, ...]:
        "The options that stand under What to download"
        return tuple(key for key in self.options if key not in (*self.weaker_checks, COMMAND))

    @property
    def has_command(self) -> bool:
        return COMMAND in self.options

    @property
    def has_open_attempts_of_all_courses(self) -> bool:
        return OPEN_ATTEMPTS in self.options

    @property
    def names_something(self) -> bool:
        return bool(self.options or self.courses or self.servers)

    def has_more_than(self, other: 'SwitchedOff') -> bool:
        return (
            # Somebody can have deleted the copy.
            self.copy not in ('', other.copy)
            or not {*self.options} <= {*other.options}
            or any(not {*ids} <= {*other.courses.get(key, ())} for key, ids in self.courses.items())
            or not {*self.servers} <= {*other.servers}
        )


def without_permissions(settings: Mapping[str, Any]) -> dict[str, Any]:
    permissions, permissions_of_a_course = keys_of_permissions(CONFIG), keys_of_permissions(COURSE_OPTIONS)
    kept = {key: value for key, value in settings.items() if key not in permissions}
    courses = kept.get('options_of_courses')
    if isinstance(courses, dict):
        kept['options_of_courses'] = {
            course_id: {
                key: value for key, value in options.items() if key not in permissions_of_a_course or value is False
            }
            if isinstance(options, dict)
            else options
            for course_id, options in courses.items()
        }
    return kept


def read_note(settings: Mapping[str, Any]) -> SwitchedOff | None:
    """
    Somebody who switches an option on and off again by hand finds it here again, because only a save of Moodle-DL takes
    it out of the note.
    @return: Only what is still off. None without a note. What can not be read in it is left out
    """
    note = settings.get(KEY_OF_THE_NOTE)
    if not isinstance(note, dict) or not note:
        return None
    options, courses = _list_in(note, 'options'), _object_in(note, 'courses')
    copy = note.get('copy')
    noted = SwitchedOff(
        options=tuple(key for key in _switches() if key in options),
        courses=_without_empty(
            {
                key: [id_ for id_ in _list_in(courses, key) if type(id_) is int and _is_course_id(str(id_))]
                for key in keys_of_permissions(COURSE_OPTIONS)
            }
        ),
        servers=tuple(dict.fromkeys(_read_servers(_list_in(note, 'servers')))),
        copy=copy if isinstance(copy, str) and _NAME_OF_A_COPY.fullmatch(copy) else '',
        is_told_by_a_run=note.get('is_told_by_a_run') is True,
    )
    return _leave_out_what_is_on(noted, settings)


def note_losses(settings: Mapping[str, Any], known_settings: Mapping[str, Any], copy: str) -> dict[str, Any]:
    """
    @param settings: What replaces the damaged file
    @param known_settings: What counted before, perhaps with an older note
    """
    noted = read_note(known_settings) or SwitchedOff()
    lost = _find_what_had_an_effect(known_settings)
    options = tuple(key for key in _switches() if key in (*noted.options, *lost.options))
    joined = SwitchedOff(
        options=options,
        courses=_without_empty(
            {
                key: (*noted.courses.get(key, ()), *lost.courses.get(key, ()))
                for key in keys_of_permissions(COURSE_OPTIONS)
                # Off for all courses says enough.
                if key not in options
            }
        ),
        servers=tuple(dict.fromkeys((*noted.servers, *lost.servers))),
        copy=copy or noted.copy,
    )
    return _with_note(settings, _leave_out_what_is_on(joined, settings))


def forget_what_is_on_again(settings: Mapping[str, Any]) -> dict[str, Any]:
    "Otherwise the note would name it again after the user has switched it off himself."
    switched_off = read_note(settings)
    return dict(settings) if switched_off is None else _with_note(settings, switched_off)


def are_settings_different(some: Mapping[str, Any], others: Mapping[str, Any]) -> bool:
    "The note is no setting."
    return _without_note(some) != _without_note(others)


def name_keys_of(switched_off: SwitchedOff) -> list[str]:
    "For the log and the command line, with the keys of config.json"
    of_courses = (f'{key} of the course {id_}' for key, ids in switched_off.courses.items() for id_ in ids)
    names = [*switched_off.options, *of_courses]
    if switched_off.servers:
        names.append(f'{SERVERS} for {", ".join(switched_off.servers)}')
    return names


def note_from(switched_off: SwitchedOff, old_note: Any) -> dict[str, Any]:
    "@param old_note: What a newer version has written into it stays."
    old_note = old_note if isinstance(old_note, dict) else {}
    known, known_of_courses = _switches(), keys_of_permissions(COURSE_OPTIONS)
    newer_options = [key for key in _list_in(old_note, 'options') if isinstance(key, str) and key not in known]
    newer_courses = {key: ids for key, ids in _object_in(old_note, 'courses').items() if key not in known_of_courses}
    return {
        **old_note,
        **asdict(switched_off),
        'options': [*switched_off.options, *newer_options],
        'courses': {**{key: list(ids) for key, ids in switched_off.courses.items()}, **newer_courses},
        'servers': list(switched_off.servers),
    }


def _with_note(settings: Mapping[str, Any], switched_off: SwitchedOff) -> dict[str, Any]:
    return {**settings, KEY_OF_THE_NOTE: note_from(switched_off, settings.get(KEY_OF_THE_NOTE))}


def _without_note(settings: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in settings.items() if key != KEY_OF_THE_NOTE}


def _leave_out_what_is_on(switched_off: SwitchedOff, settings: Mapping[str, Any]) -> SwitchedOff:
    allowed_servers = _read_servers(_list_in(settings, SERVERS))
    return replace(
        switched_off,
        options=tuple(key for key in switched_off.options if not _is_on(settings, key)),
        # A "no" of the user for this course is his choice too.
        courses=_without_empty(
            {
                key: [id_ for id_ in ids if key not in _options_of(settings, id_)]
                for key, ids in switched_off.courses.items()
                if not _is_on(settings, key)
            }
        ),
        servers=tuple(server for server in switched_off.servers if server not in allowed_servers),
    )


def _find_what_had_an_effect(settings: Mapping[str, Any]) -> SwitchedOff:
    options = tuple(key for key in _switches() if _is_on(settings, key) and _has_an_effect_somewhere(settings, key))
    saved_servers = _list_in(settings, SERVERS)
    servers = _read_servers(saved_servers)
    return SwitchedOff(
        options=options,
        courses=_without_empty(
            {
                key: _find_courses_with_an_effect(settings, key)
                for key in keys_of_permissions(COURSE_OPTIONS)
                if key not in options
            }
        ),
        # One unreadable entry makes the whole list count for nothing.
        servers=tuple(dict.fromkeys(servers)) if len(servers) == len(saved_servers) else (),
    )


def _has_an_effect_somewhere(settings: Mapping[str, Any], key: str) -> bool:
    only_with = CONFIG[key].only_with
    if not only_with or _is_on(settings, only_with):
        return True
    return only_with in COURSE_OPTIONS and any(
        isinstance(its_options, dict) and its_options.get(only_with) is True and key not in its_options
        for its_options in _object_in(settings, 'options_of_courses').values()
    )


def _find_courses_with_an_effect(settings: Mapping[str, Any], key: str) -> list[int]:
    only_with = COURSE_OPTIONS[key].only_with

    def has_an_effect(its_options: dict[str, Any]) -> bool:
        if its_options.get(key) is not True:
            return False
        if only_with in COURSE_OPTIONS and only_with in its_options:
            return its_options[only_with] is True
        return not only_with or _is_on(settings, only_with)

    return [
        int(course_id)
        for course_id, its_options in _object_in(settings, 'options_of_courses').items()
        if _is_course_id(course_id) and isinstance(its_options, dict) and has_an_effect(its_options)
    ]


def _switches() -> tuple[str, ...]:
    return tuple(key for key in keys_of_permissions(CONFIG) if key != SERVERS)


def _without_empty(courses: Mapping[str, Iterable[int]]) -> dict[str, tuple[int, ...]]:
    "Each course once"
    unique = {key: tuple(dict.fromkeys(ids)) for key, ids in courses.items()}
    return {key: ids for key, ids in unique.items() if ids}


def _is_course_id(value: str) -> bool:
    return value.isdecimal() and len(value) <= _LONGEST_ID and int(value) > 0


def _is_on(settings: Mapping[str, Any], key: str) -> bool:
    value = settings.get(key)
    if key == COMMAND:
        return isinstance(value, str) and bool(value.strip())
    return bool(value) if key in _LOOSELY_READ_OPTIONS else value is True


def _options_of(settings: Mapping[str, Any], course_id: int) -> dict[str, Any]:
    return _object_in(_object_in(settings, 'options_of_courses'), str(course_id))


def _object_in(settings: Mapping[str, Any], key: str) -> dict[str, Any]:
    value = settings.get(key)
    return value if isinstance(value, dict) else {}


def _list_in(settings: Mapping[str, Any], key: str) -> list[Any]:
    value = settings.get(key)
    return value if isinstance(value, list) else []


def _read_servers(values: list[Any]) -> list[str]:
    servers = []
    for value in values:
        if isinstance(value, str) and len(value) <= _LONGEST_SERVER:
            try:
                servers.append(read_unencrypted_server(value))
            except NoServerError:
                continue
    return servers
