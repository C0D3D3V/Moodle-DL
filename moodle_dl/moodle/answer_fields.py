"""
Picks the needed fields out of an answer of a web service function.

A missing field and a scalar that is null are allowed. Moodle never sends null or another type for a list or an object
(external_api::clean_returnvalue checks that), so such an answer is damaged and must not be used in parts.
"""

from collections.abc import Mapping

from moodle_dl.moodle.request_helper import RequestRejectedError

_LARGEST_NUMBER_IN_DATABASE = 2**63 - 1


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


def get_whole_number(answer: Mapping, key: str) -> int:
    "@return: 0 for everything that is no usable number, because a size or a time can be unknown"
    try:
        number = int(answer.get(key))
    except (TypeError, ValueError, OverflowError):
        return 0
    return number if abs(number) <= _LARGEST_NUMBER_IN_DATABASE else 0


def select_files(answer: Mapping, key: str) -> list[dict]:
    "The fields of each file that ResultBuilder needs."
    result = []
    for file in get_objects(answer, key):
        fields = {name: get_text(file, name) for name in ('filename', 'filepath', 'fileurl')}
        fields['isexternalfile'] = get_number(file, 'isexternalfile')
        for name in ('filesize', 'timemodified'):
            fields[name] = get_whole_number(file, name) if file.get(name) is not None else None
        result.append({name: value for name, value in fields.items() if value is not None})
    return result


def _get(answer: Mapping, key: str, expected_type: type | tuple[type, ...], default, is_null_allowed: bool = False):
    value = answer.get(key, default)
    if isinstance(value, expected_type) or (value is None and is_null_allowed):
        return value
    raise MalformedAnswerError(f'The field {key!r} in the answer of Moodle has the wrong type.')
