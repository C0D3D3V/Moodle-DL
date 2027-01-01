"""
Picks the needed fields out of an answer of a web service function.

A missing field and a scalar that is null are allowed. Moodle never sends null or another type for a list or an object
(external_api::clean_returnvalue checks that), so such an answer is damaged and must not be used in parts.
"""

from collections.abc import Mapping

from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.sqlite_transaction import LARGEST_NUMBER_IN_DATABASE


class MalformedAnswerError(RequestRejectedError):
    """A field of an answer has another type than Moodle promises."""


def get_objects(answer: Mapping, key: str) -> list[dict]:
    items = _get(answer, key, list, [])
    if not all(isinstance(item, dict) for item in items):
        raise MalformedAnswerError(f'The list {key!r} in the answer of Moodle contains something else than objects.')
    return items


def get_object(answer: Mapping, key: str) -> dict:
    return _get(answer, key, dict, {})


def get_text(answer: Mapping, key: str) -> str | None:
    return _get(answer, key, str, None, is_null_allowed=True)


def get_number(answer: Mapping, key: str) -> int | float | None:
    return _get(answer, key, (int, float), None, is_null_allowed=True)


def parse_whole_number(value: object) -> int | None:
    "@return: None for everything that is no usable number. Moodle can also send a number as text."
    if isinstance(value, str) and value.isdecimal() and len(value) < 19:
        return int(value)
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
    # Not true for NaN either
    return int(value) if is_number and abs(value) <= LARGEST_NUMBER_IN_DATABASE else None


def get_whole_number(item: Mapping, key: str) -> int:
    "@return: 0 for everything that is no usable number"
    return parse_whole_number(item.get(key)) or 0


def get_file_size(file: Mapping) -> int:
    "@return: 0 for an unknown size, also if Moodle sends no whole number. A negative number stays as it is."
    size = file.get('filesize')
    is_whole_number = isinstance(size, int) and not isinstance(size, bool)
    return size if is_whole_number and abs(size) <= LARGEST_NUMBER_IN_DATABASE else 0


def get_file_time(file: Mapping) -> int:
    "@return: Unix seconds, 0 for an unknown time, also if Moodle sends no number. A negative number stays as it is."
    try:
        number = int(file.get('timemodified'))
    except (TypeError, ValueError, OverflowError):
        return 0
    return number if abs(number) <= LARGEST_NUMBER_IN_DATABASE else 0


def select_files(answer: Mapping, key: str) -> list[dict]:
    "The fields of each file that ResultBuilder needs."
    result = []
    for file in get_objects(answer, key):
        fields = {name: get_text(file, name) for name in ('filename', 'filepath', 'fileurl')}
        fields['isexternalfile'] = get_number(file, 'isexternalfile')
        for name, get_usable_value in (('filesize', get_file_size), ('timemodified', get_file_time)):
            # A 0 for a missing field would make a remembered answer invalid. Reading it again can log a view.
            fields[name] = get_usable_value(file) if file.get(name) is not None else None
        result.append({name: value for name, value in fields.items() if value is not None})
    return result


def _get(answer: Mapping, key: str, expected_type: type | tuple[type, ...], default, is_null_allowed: bool = False):
    value = answer.get(key, default)
    if isinstance(value, expected_type) or (value is None and is_null_allowed):
        return value
    raise MalformedAnswerError(f'The field {key!r} in the answer of Moodle has the wrong type.')


class DamagedAnswerError(RuntimeError):
    """
    The answer as a whole is not what was asked for, so the course or the list is left out. MalformedAnswerError is for
    an answer about one activity, and counts as a refusal of Moodle.
    """
