"""
What is off since a damaged config.json was replaced. config.json keeps a note of it, so that the user learns it also
after a restart. The note is no permission: only the message about it reads it.
"""

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from typing import Any

from moodle_dl.moodle.login_guard import NoServerError, read_unencrypted_server
from moodle_dl.types import VIEW_LOGGING_MODS

KEY_OF_THE_NOTE = 'switched_off_after_damage'
SERVERS = 'send_token_unencrypted_to'
OPEN_ATTEMPTS = 'download_open_quiz_attempts'
ALL_LESSON_PAGES = 'download_all_lesson_pages'


def view_logging_option(mod: str) -> str:
    "The key in config.json that allows downloads of this activity type to log a view."
    return f'download_{mod}_and_log_view'


OPTIONS_THAT_LOG_A_VIEW = (
    'download_submissions',
    'download_lessons',
    ALL_LESSON_PAGES,
    *map(view_logging_option, VIEW_LOGGING_MODS),
)
WEAKER_CHECKS = ('skip_cert_verify', 'allow_insecure_ssl', 'use_all_ciphers')
_OPTIONS = (*OPTIONS_THAT_LOG_A_VIEW, OPEN_ATTEMPTS, *WEAKER_CHECKS)
# What the user is warned about before he allows it. All are off by default.
PERMISSIONS = (SERVERS, *_OPTIONS)

# For these, every value that is not empty counts as true.
_LOOSELY_READ_OPTIONS = ('download_submissions', 'download_lessons')
_NAME_OF_A_COPY = re.compile(r'config\.json\.broken[0-9]{0,9}')
_LONGEST_SERVER = 300
_LONGEST_ID = 18


@dataclass(frozen=True)
class SwitchedOff:
    # Keys of config.json
    options: tuple[str, ...] = ()
    # Whose open quiz attempts were saved because of an option of the course
    courses: tuple[int, ...] = ()
    servers: tuple[str, ...] = ()
    # The name of the damaged file beside config.json, or empty
    copy: str = ''
    # A run on the command line has said it. The window does not count that.
    is_told_by_a_run: bool = False

    @property
    def views(self) -> tuple[str, ...]:
        return tuple(key for key in self.options if key in OPTIONS_THAT_LOG_A_VIEW)

    @property
    def weaker_checks(self) -> tuple[str, ...]:
        return tuple(key for key in self.options if key in WEAKER_CHECKS)

    @property
    def has_open_attempts_of_all_courses(self) -> bool:
        return OPEN_ATTEMPTS in self.options

    @property
    def names_something(self) -> bool:
        return bool(self.options or self.courses or self.servers)

    def has_more_than(self, other: 'SwitchedOff') -> bool:
        return (
            self.copy != other.copy
            or not {*self.options} <= {*other.options}
            or not {*self.courses} <= {*other.courses}
            or not {*self.servers} <= {*other.servers}
        )


def without_permissions(settings: Mapping[str, Any]) -> dict[str, Any]:
    kept = {key: value for key, value in settings.items() if key not in PERMISSIONS}
    courses = kept.get('options_of_courses')
    if isinstance(courses, dict):
        kept['options_of_courses'] = {
            course_id: {key: value for key, value in options.items() if key != OPEN_ATTEMPTS or value is False}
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
    options, courses = _list_in(note, 'options'), _list_in(note, 'courses')
    copy = note.get('copy')
    noted = SwitchedOff(
        options=tuple(key for key in _OPTIONS if key in options),
        courses=tuple(dict.fromkeys(id_ for id_ in courses if type(id_) is int and _is_course_id(str(id_)))),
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
    joined = SwitchedOff(
        options=tuple(key for key in _OPTIONS if key in (*noted.options, *lost.options)),
        courses=tuple(dict.fromkeys((*noted.courses, *lost.courses))),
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


def note_that_a_run_told(settings: Mapping[str, Any]) -> dict[str, Any]:
    "@return: The new note"
    return note_from(
        replace(read_note(settings) or SwitchedOff(), is_told_by_a_run=True), settings.get(KEY_OF_THE_NOTE)
    )


def name_keys_of(switched_off: SwitchedOff) -> list[str]:
    "For the log and the command line, with the keys of config.json"
    names = [*switched_off.options, *(f'{OPEN_ATTEMPTS} of the course {id_}' for id_ in switched_off.courses)]
    if switched_off.servers:
        names.append(f'{SERVERS} for {", ".join(switched_off.servers)}')
    return names


def note_from(switched_off: SwitchedOff, old_note: Any = None) -> dict[str, Any]:
    "@param old_note: What a newer version has written into it stays."
    old_note = old_note if isinstance(old_note, dict) else {}
    note = {name: list(value) if isinstance(value, tuple) else value for name, value in asdict(switched_off).items()}
    note['options'] += [key for key in _list_in(old_note, 'options') if isinstance(key, str) and key not in _OPTIONS]
    return {**old_note, **note}


def _with_note(settings: Mapping[str, Any], switched_off: SwitchedOff) -> dict[str, Any]:
    return {**settings, KEY_OF_THE_NOTE: note_from(switched_off, settings.get(KEY_OF_THE_NOTE))}


def _without_note(settings: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in settings.items() if key != KEY_OF_THE_NOTE}


def _leave_out_what_is_on(switched_off: SwitchedOff, settings: Mapping[str, Any]) -> SwitchedOff:
    allowed_servers = _read_servers(_list_in(settings, SERVERS))
    is_on_for_all = _is_on(settings, OPEN_ATTEMPTS)
    return replace(
        switched_off,
        options=tuple(key for key in switched_off.options if not _is_on(settings, key)),
        # A "no" of the user for this course is his choice too.
        courses=()
        if is_on_for_all
        else tuple(id_ for id_ in switched_off.courses if OPEN_ATTEMPTS not in _options_of(settings, id_)),
        servers=tuple(server for server in switched_off.servers if server not in allowed_servers),
    )


def _find_what_had_an_effect(settings: Mapping[str, Any]) -> SwitchedOff:
    options = [key for key in _OPTIONS if _is_on(settings, key)]
    if 'download_lessons' not in options and ALL_LESSON_PAGES in options:
        options.remove(ALL_LESSON_PAGES)
    are_quizzes_on = settings.get('download_quizzes') is True
    if OPEN_ATTEMPTS in options and not are_quizzes_on:
        options.remove(OPEN_ATTEMPTS)
    courses = settings.get('options_of_courses') if are_quizzes_on and OPEN_ATTEMPTS not in options else None
    saved_servers = _list_in(settings, SERVERS)
    servers = _read_servers(saved_servers)
    return SwitchedOff(
        options=tuple(options),
        courses=tuple(
            int(course_id)
            for course_id, its_options in (courses.items() if isinstance(courses, dict) else ())
            if _is_course_id(course_id) and isinstance(its_options, dict) and its_options.get(OPEN_ATTEMPTS) is True
        ),
        # One unreadable entry makes the whole list count for nothing.
        servers=tuple(dict.fromkeys(servers)) if len(servers) == len(saved_servers) else (),
    )


def _is_course_id(value: str) -> bool:
    return value.isdecimal() and len(value) <= _LONGEST_ID and int(value) > 0


def _is_on(settings: Mapping[str, Any], key: str) -> bool:
    value = settings.get(key)
    return bool(value) if key in _LOOSELY_READ_OPTIONS else value is True


def _options_of(settings: Mapping[str, Any], course_id: int) -> dict[str, Any]:
    courses = settings.get('options_of_courses')
    options = courses.get(str(course_id)) if isinstance(courses, dict) else None
    return options if isinstance(options, dict) else {}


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
