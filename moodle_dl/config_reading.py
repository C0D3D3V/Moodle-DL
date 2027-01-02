"""
What a wrong value in config.json means for a run. If its meaning is clear, it is used. Otherwise the default counts,
except if the option leaves something out or says where files go. Then the course is left out, or the run ends. No text
here has a value, because it can be a password.
"""

import json
import logging
from collections.abc import Collection, Iterator, Mapping
from typing import Any

from moodle_dl.config_kinds import Reading, WrongValue
from moodle_dl.config_migrations import FLAT_KEYS
from moodle_dl.config_schema import CONFIG, COURSE_OPTIONS, FORMER_KEYS, KEY_OF_AN_OLD_WIZARD

_COURSES = 'options_of_courses'
_FOLDERS = ('download_path', 'misc_files_path')
# ConfigHelper.check_choice_of_courses() knows which of them count.
_CHOICE_OF_COURSES = ('course_filter_mode', 'download_course_ids', 'dont_download_course_ids')
_LISTS_OF_WEBSITES = ('download_domains_whitelist', 'download_domains_blacklist')
# The window shows them in no field of its page Settings.
KEYS_WITHOUT_A_FIELD = ('always_skip_files', _COURSES)


class UnreadableSettingError(ValueError):
    "Nobody knows what has to be left out, or where the files go."

    def __init__(self, keys: tuple[str, ...], wrong_values: tuple[WrongValue, ...]):
        """
        @param keys: Of config.json, in the order of the schema
        @param wrong_values: Of these keys
        """
        has_field = any(key not in KEYS_WITHOUT_A_FIELD for key in keys)
        place = 'in the window under Settings, or in config.json' if has_field else 'in config.json'
        super().__init__(f'{describe_unreadable(wrong_values)} Nothing was downloaded. Correct it {place}.')
        self.keys = keys


def check_settings_of_a_run(settings: Mapping[str, Any]) -> None:
    "@raise UnreadableSettingError: With all settings that end a run, except the choice of courses"
    are_links_wanted = CONFIG['download_linked_files'].read_from(settings).value
    _check(
        [
            option.key
            for option in CONFIG.options
            if option.must_be_readable
            and option.key not in _CHOICE_OF_COURSES
            and (are_links_wanted or option.key not in _LISTS_OF_WEBSITES)
        ],
        settings,
    )


def check_folders(settings: Mapping[str, Any]) -> None:
    "@raise UnreadableSettingError: One of them is no text, so nothing may be changed in any folder."
    _check(_FOLDERS, settings)


def read_or_raise(settings: Mapping[str, Any], key: str) -> Any:
    "@raise UnreadableSettingError: No default may take the place of this option."
    _check([key], settings)
    return CONFIG[key].read_from(settings).value


def is_unreadable(settings: Mapping[str, Any], key: str) -> bool:
    return bool(_find_unreadable(key, settings))


def find_unreadable_options_of_course(settings: Mapping[str, Any], course_id: int) -> tuple[WrongValue, ...]:
    "@return: Those because of which the course is left out"
    return tuple(wrong for wrong in read_options_of_course(settings, course_id).wrong_values if _stops(wrong))


def read_options_of_course(settings: Mapping[str, Any], course_id: int) -> Reading:
    "@return: An object, empty if the course has no options or nobody can read them"
    courses, course_id = settings.get(_COURSES), str(course_id)
    if not isinstance(courses, dict) or course_id not in courses:
        return Reading({})
    return COURSE_OPTIONS.read(courses[course_id], f'{_COURSES}.{course_id}')


def keys_of_options_of_course(wrong_values: tuple[WrongValue, ...]) -> tuple[str, ...]:
    "@return: All that must be readable if the options are no object, each once and in the order of the schema"
    wrong_keys = {wrong.option.key if wrong.option else None for wrong in wrong_values}
    return tuple(
        option.key
        for option in COURSE_OPTIONS.options
        if option.must_be_readable and (None in wrong_keys or option.key in wrong_keys)
    )


def describe_wrong_values(settings: Mapping[str, Any]) -> Iterator[tuple[int, str]]:
    """
    Not those that end a run or leave a course out, because the run says it.
    @return: The level of the log, and the text
    """
    for option in CONFIG.options:
        if option.is_read_elsewhere:
            continue
        for wrong in option.read_from(settings).wrong_values:
            if wrong.is_understood:
                yield logging.WARNING, f'{_name(wrong)} Its meaning is clear, so it is used anyway.'
            elif not _stops(wrong):
                yield logging.ERROR, f'{_name(wrong)} {_describe_what_counts(wrong)}'
    if not CONFIG['download_linked_files'].read_from(settings).value:
        for key in _LISTS_OF_WEBSITES:
            for wrong in _find_unreadable(key, settings):
                yield logging.WARNING, f'{_name(wrong)} It is only needed for linked files, and they are off.'


def describe_unknown_keys(settings: Mapping[str, Any]) -> Iterator[str]:
    explained = (*FORMER_KEYS, *FLAT_KEYS, KEY_OF_AN_OLD_WIZARD)
    for path in CONFIG.find_unknown_keys(settings):
        if path not in explained:
            yield f'Moodle-DL does not know {path} in config.json, so it has no effect. Is it a typing mistake?'


def _check(keys: Collection[str], settings: Mapping[str, Any]) -> None:
    wrong_values = {key: found for key in keys if (found := _find_unreadable(key, settings))}
    if wrong_values:
        raise UnreadableSettingError(tuple(wrong_values), sum(wrong_values.values(), ()))


def _find_unreadable(key: str, settings: Mapping[str, Any]) -> tuple[WrongValue, ...]:
    return tuple(
        wrong
        for wrong in CONFIG[key].read_from(settings).wrong_values
        # What is wrong in the options of one course only costs this course.
        if not wrong.is_understood and (key != _COURSES or wrong.path == _COURSES)
    )


def _stops(wrong: WrongValue) -> bool:
    return not wrong.is_understood and (wrong.option is None or wrong.option.must_be_readable)


def _name(wrong: WrongValue) -> str:
    return f'{wrong.path} in config.json must be {wrong.expected}.'


def describe_unreadable(wrong_values: tuple[WrongValue, ...]) -> str:
    return ' '.join(map(_name, wrong_values))


def _describe_what_counts(wrong: WrongValue) -> str:
    option = wrong.option
    if option.needs_permission is not None:
        return 'It is off.'
    if option.default in (None, '') or not isinstance(option.default, bool | int | str):
        return 'It is ignored.'
    return f'Its default counts: {json.dumps(option.default)}.'
