"""
The kinds of values that an option in config.json can have. They can contain each other. Each one knows in words what it
expects, finds what is wrong with a value, reads it if its meaning is clear anyway, and describes itself as JSON Schema.
"""

import copy
import re
from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum, auto
from functools import cached_property
from typing import Any

_LINK = re.compile(r'\[([^]]+)\]\([^)]+\)')
_SEPARATORS = re.compile(r'[,;\s]+')
# Python refuses to read numbers with thousands of digits.
_NUMBER = re.compile(r'[0-9]{1,18}')
_UNCLEAR = object()
_WORDS_FOR_TRUE = ('true', 'yes', 'on', '1')
_WORDS_FOR_FALSE = ('false', 'no', 'off', '0')


@dataclass(frozen=True)
class Problem:
    # Like options_of_courses.101.excluded_sections[0]
    path: str
    # Like "true or false"
    expected: str


@dataclass(frozen=True)
class WrongValue(Problem):
    # Its meaning is clear, like "false" in place of false.
    is_understood: bool = False
    # The innermost one that it belongs to. None outside of an option, like an entry of options_of_courses
    option: 'Option | None' = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class Reading:
    "What a value means"

    # Of an object or a list its readable part, otherwise None if nobody can read it
    value: Any = field(repr=False)
    wrong_values: tuple[WrongValue, ...] = ()

    @property
    def is_readable(self) -> bool:
        return all(wrong.is_understood for wrong in self.wrong_values)


class Kind(ABC):
    @property
    @abstractmethod
    def expected(self) -> str:
        'In words, as the end of a sentence like "download_forums must be ..."'

    @property
    def expected_many(self) -> str:
        'The same for the entries of a list, as the end of "a list of ..."'
        return 'values'

    @abstractmethod
    def find_problems(self, value: Any, path: str = '') -> list[Problem]:
        "@return: Empty if the value is as expected. Keys that nobody knows are no problem, see find_unknown_keys()."

    @abstractmethod
    def read(self, value: Any, path: str = '') -> Reading:
        "Missing keys are not named, see find_problems()."

    def _understood(self, value: Any, path: str) -> Reading:
        return Reading(value, (WrongValue(path, self.expected, is_understood=True),))

    def _unreadable(self, path: str, value: Any = None) -> Reading:
        return Reading(value, (WrongValue(path, self.expected),))

    def find_unknown_keys(self, value: Any, path: str = '') -> list[str]:
        "@return: The path of each key that is not in the schema. Most of them are typing mistakes."
        return []

    @abstractmethod
    def to_json_schema(self) -> dict[str, Any]:
        pass

    def accepts(self, value: Any) -> bool:
        return not self.find_problems(value)


class _SimpleKind(Kind):
    "A value without parts"

    @abstractmethod
    def _fits(self, value: Any) -> bool:
        pass

    def find_problems(self, value: Any, path: str = '') -> list[Problem]:
        return [] if self._fits(value) else [Problem(path, self.expected)]

    def _understand(self, value: Any) -> Any:
        "@return: What a value that does not fit clearly means, or _UNCLEAR"
        return _UNCLEAR

    def _normalize(self, value: Any) -> Any:
        "@param value: One that fits"
        return value

    def read(self, value: Any, path: str = '') -> Reading:
        if self._fits(value):
            return Reading(self._normalize(value))
        meaning = self._understand(value)
        return self._unreadable(path) if meaning is _UNCLEAR else self._understood(meaning, path)


@dataclass(frozen=True)
class Switch(_SimpleKind):
    expected = 'true or false'

    def _fits(self, value: Any) -> bool:
        return isinstance(value, bool)

    def _understand(self, value: Any) -> Any:
        if not isinstance(value, str | int | float):
            return _UNCLEAR
        word = str(int(value) if value in (0, 1) else value).strip().lower()
        return word in _WORDS_FOR_TRUE if word in (*_WORDS_FOR_TRUE, *_WORDS_FOR_FALSE) else _UNCLEAR

    def to_json_schema(self) -> dict[str, Any]:
        return {'type': 'boolean'}


@dataclass(frozen=True)
class WholeNumber(_SimpleKind):
    least: int = 0
    # A higher number is no problem, it counts as this one.
    limit: int | None = None

    expected_many = 'whole numbers'

    @property
    def expected(self) -> str:
        return 'a whole number above 0' if self.least == 1 else f'a whole number from {self.least}'

    def _fits(self, value: Any) -> bool:
        return _is_whole(value) and value >= self.least

    def _normalize(self, value: Any) -> Any:
        return int(value)

    def _understand(self, value: Any) -> Any:
        number = value.strip() if isinstance(value, str) else ''
        return int(number) if _NUMBER.fullmatch(number) and int(number) >= self.least else _UNCLEAR

    def to_json_schema(self) -> dict[str, Any]:
        limit = {} if self.limit is None else {'maximum': self.limit}
        return {'type': 'integer', 'minimum': self.least, **limit}


@dataclass(frozen=True)
class Identifier(_SimpleKind):
    "A whole number, also as a text"

    expected = 'a whole number'
    expected_many = 'whole numbers'

    def _fits(self, value: Any) -> bool:
        return _is_whole(value) or (isinstance(value, str) and value.strip().isdecimal())

    def _normalize(self, value: Any) -> Any:
        return int(value)

    def to_json_schema(self) -> dict[str, Any]:
        # The pattern only counts for a text.
        return {'type': ['integer', 'string'], 'pattern': r'^\s*[0-9]+\s*$'}


@dataclass(frozen=True)
class Text(_SimpleKind):
    # Empty if every text is allowed
    choices: tuple[str, ...] = ()
    # For names and passwords: 2024 without quotes is clear. A folder or a server is no number.
    can_be_a_number: bool = field(default=False, kw_only=True)

    expected_many = 'texts'

    @property
    def expected(self) -> str:
        if not self.choices:
            return 'a text'
        *others, last = (f'"{choice}"' for choice in self.choices)
        return f'{", ".join(others)} or {last}' if others else last

    def _fits(self, value: Any) -> bool:
        return isinstance(value, str) and (not self.choices or value in self.choices)

    def _understand(self, value: Any) -> Any:
        if self.can_be_a_number and type(value) is int:
            return str(value)
        word = value.strip().lower() if isinstance(value, str) else None
        return word if word in self.choices else _UNCLEAR

    def to_json_schema(self) -> dict[str, Any]:
        return {'type': 'string', **({'enum': list(self.choices)} if self.choices else {})}


@dataclass(frozen=True)
class Nothing(_SimpleKind):
    expected = 'null'

    def _fits(self, value: Any) -> bool:
        return value is None

    def _understand(self, value: Any) -> Any:
        return None if value is False else _UNCLEAR

    def to_json_schema(self) -> dict[str, Any]:
        return {'type': 'null'}


@dataclass(frozen=True)
class OneOf(Kind):
    kinds: tuple[Kind, ...]

    @property
    def expected(self) -> str:
        return ' or '.join(kind.expected for kind in self.kinds)

    def find_problems(self, value: Any, path: str = '') -> list[Problem]:
        return [] if any(kind.accepts(value) for kind in self.kinds) else [Problem(path, self.expected)]

    def read(self, value: Any, path: str = '') -> Reading:
        readings = [kind.read(value, path) for kind in self.kinds]
        fitting = next((reading for reading in readings if not reading.wrong_values), None)
        if fitting is not None:
            return fitting
        clear = next((reading for reading in readings if reading.is_readable), None)
        return self._unreadable(path) if clear is None else self._understood(clear.value, path)

    def find_unknown_keys(self, value: Any, path: str = '') -> list[str]:
        fitting = next((kind for kind in self.kinds if kind.accepts(value)), None)
        return [] if fitting is None else fitting.find_unknown_keys(value, path)

    def to_json_schema(self) -> dict[str, Any]:
        return {'anyOf': [kind.to_json_schema() for kind in self.kinds]}


@dataclass(frozen=True)
class ListOf(Kind):
    kind: Kind
    # What the entries are, if their kind does not say enough: "a list of <entries>"
    entries: str = ''
    # No entry contains a comma or a space, so one text can name several.
    can_be_split: bool = field(default=False, kw_only=True)

    @property
    def expected(self) -> str:
        return f'a list of {self.entries or self.kind.expected_many}'

    def find_problems(self, value: Any, path: str = '') -> list[Problem]:
        if not isinstance(value, list):
            return [Problem(path, self.expected)]
        return [
            problem
            for index, entry in enumerate(value)
            for problem in self.kind.find_problems(entry, f'{path}[{index}]')
        ]

    def read(self, value: Any, path: str = '') -> Reading:
        if isinstance(value, list):
            readings = [self.kind.read(entry, f'{path}[{index}]') for index, entry in enumerate(value)]
            return Reading(
                [reading.value for reading in readings if reading.is_readable],
                tuple(wrong for reading in readings for wrong in reading.wrong_values),
            )
        if value is False or value == {} or (isinstance(value, str) and not value.strip()):
            return self._understood([], path)
        is_splittable = self.can_be_split and isinstance(value, str)
        entries = [entry for entry in _SEPARATORS.split(value) if entry] if is_splittable else [value]
        readings = [self.kind.read(entry) for entry in entries]
        # An object in place of a list is no entry without its brackets, and true is no number.
        if isinstance(value, dict | bool) or not all(reading.is_readable for reading in readings):
            return self._unreadable(path, [])
        return self._understood([reading.value for reading in readings], path)

    def find_unknown_keys(self, value: Any, path: str = '') -> list[str]:
        entries = value if isinstance(value, list) else []
        return [
            key for index, entry in enumerate(entries) for key in self.kind.find_unknown_keys(entry, f'{path}[{index}]')
        ]

    def to_json_schema(self) -> dict[str, Any]:
        return {'type': 'array', 'items': self.kind.to_json_schema()}


class _ObjectKind(Kind):
    expected = 'an object'
    expected_many = 'objects'

    def _read_no_object(self, value: Any, path: str) -> Reading:
        # Some programs write an empty object as a list.
        is_empty = value is None or value is False or value == [] or (isinstance(value, str) and not value.strip())
        return self._understood({}, path) if is_empty else self._unreadable(path, {})


@dataclass(frozen=True)
class MapOf(_ObjectKind):
    "An object whose keys the user chooses, like the ids of courses"

    kind: Kind

    def find_problems(self, value: Any, path: str = '') -> list[Problem]:
        if not isinstance(value, dict):
            return [Problem(path, self.expected)]
        return [problem for key, entry in value.items() for problem in self.kind.find_problems(entry, _join(path, key))]

    def read(self, value: Any, path: str = '') -> Reading:
        if not isinstance(value, dict):
            return self._read_no_object(value, path)
        readings = {key: self.kind.read(entry, _join(path, key)) for key, entry in value.items()}
        return Reading(
            {key: reading.value for key, reading in readings.items() if reading.is_readable},
            tuple(wrong for reading in readings.values() for wrong in reading.wrong_values),
        )

    def find_unknown_keys(self, value: Any, path: str = '') -> list[str]:
        entries = value if isinstance(value, dict) else {}
        return [key for name, entry in entries.items() for key in self.kind.find_unknown_keys(entry, _join(path, name))]

    def to_json_schema(self) -> dict[str, Any]:
        return {'type': 'object', 'additionalProperties': self.kind.to_json_schema()}


class Risk(Enum):
    "Why an option needs the permission of the user"

    SEEN_BY_TEACHERS = auto()
    # Moodle can hand in an attempt.
    HANDED_IN = auto()
    WEAKER_CHECK = auto()
    TOKEN_READABLE = auto()
    # Of the user, and not of Moodle-DL. It may do all that he may do.
    STARTS_A_PROGRAM = auto()


@dataclass(frozen=True)
class Option:
    key: str
    kind: Kind
    # What it does, for students. One or two sentences that stand in the table of the reference.
    text: str
    # What counts if the key is missing. None if there is no such value.
    default: Any = None
    # The same in words, where the value does not say enough
    default_in_words: str = ''
    # Everything else that the user should know. Stands below the table.
    more: str = ''
    # The first version that knows this key
    since: str = ''
    is_secret: bool = False
    # Without it, the object that it stands in can not be used.
    is_required: bool = False
    # Whether the command line has a flag with the same name, which wins over config.json
    has_flag: bool = False
    # Its text has to warn of this risk. After a damaged file it is off, and the user learns that (switched_off.py).
    needs_permission: Risk | None = None
    # The key of a switch without which this option has no effect
    only_with: str = ''
    # It leaves something out or says where files go. If nobody can read it, no default takes its place.
    must_be_readable: bool = False
    # Its value is read somewhere else, where the log also names what is wrong with it.
    is_read_elsewhere: bool = False

    def read_from(self, settings: Mapping[str, Any], path: str = '') -> Reading:
        """
        @param settings: The object that the option stands in
        @return: The default, also for null and for a value that nobody can read. Of an unreadable object or list its
            readable part
        """
        if self.key not in settings:
            return Reading(copy.deepcopy(self.default))
        value, path = settings[self.key], _join(path, self.key)
        if self.needs_permission is not None:
            # Somebody has to have switched it on without any doubt.
            is_clear = self.kind.accepts(value)
            return Reading(value) if is_clear else Reading(copy.deepcopy(self.default), (self._wrong(path),))
        if value is None and not self.kind.accepts(None):
            return Reading(copy.deepcopy(self.default), (self._wrong(path, is_understood=True),))
        reading = self.kind.read(value, path)
        return Reading(
            copy.deepcopy(self.default) if reading.value is None else reading.value,
            tuple(wrong if wrong.option else replace(wrong, option=self) for wrong in reading.wrong_values),
        )

    def _wrong(self, path: str, is_understood: bool = False) -> WrongValue:
        return WrongValue(path, self.kind.expected, is_understood, self)

    def to_json_schema(self) -> dict[str, Any]:
        # Editors show the description as plain text.
        description = _LINK.sub(r'\1', f'{self.text} {self.more}'.strip()).replace('**', '')
        schema = {**self.kind.to_json_schema(), 'description': description}
        if self.default is not None:
            schema['default'] = copy.deepcopy(self.default)
        if self.is_secret:
            schema['writeOnly'] = True
        return schema


@dataclass(frozen=True)
class Fields(_ObjectKind):
    "An object with fixed keys"

    options: tuple[Option, ...]
    # Another program defines further keys.
    has_foreign_keys: bool = field(default=False, kw_only=True)

    @cached_property
    def _by_key(self) -> dict[str, Option]:
        return {option.key: option for option in self.options}

    def __contains__(self, key: str) -> bool:
        return key in self._by_key

    def __getitem__(self, key: str) -> Option:
        "@raise KeyError: The schema lacks this key."
        return self._by_key[key]

    def default_of(self, key: str) -> Any:
        "@return: A copy, so the caller may change it"
        return copy.deepcopy(self[key].default)

    def find_problems(self, value: Any, path: str = '') -> list[Problem]:
        if not isinstance(value, dict):
            return [Problem(path, self.expected)]
        missing = [
            Problem(_join(path, option.key), option.kind.expected)
            for option in self.options
            if option.is_required and option.key not in value
        ]
        return missing + [
            problem
            for option, entry in self._known_entries(value)
            for problem in option.kind.find_problems(entry, _join(path, option.key))
        ]

    def read(self, value: Any, path: str = '') -> Reading:
        "@return: With the values of all keys that are there, also of unknown ones"
        if not isinstance(value, dict):
            return self._read_no_object(value, path)
        readings = {option.key: option.read_from(value, path) for option, _entry in self._known_entries(value)}
        return Reading(
            {**value, **{key: reading.value for key, reading in readings.items()}},
            tuple(wrong for reading in readings.values() for wrong in reading.wrong_values),
        )

    def find_unknown_keys(self, value: Any, path: str = '') -> list[str]:
        if not isinstance(value, dict):
            return []
        unknown = [] if self.has_foreign_keys else [_join(path, key) for key in value if key not in self]
        return unknown + [
            key
            for option, entry in self._known_entries(value)
            for key in option.kind.find_unknown_keys(entry, _join(path, option.key))
        ]

    def _known_entries(self, value: dict[str, Any]) -> Iterator[tuple[Option, Any]]:
        return ((option, value[option.key]) for option in self.options if option.key in value)

    def to_json_schema(self) -> dict[str, Any]:
        required = [option.key for option in self.options if option.is_required]
        return {
            'type': 'object',
            'properties': {option.key: option.to_json_schema() for option in self.options},
            **({'required': required} if required else {}),
        }


def _is_whole(value: Any) -> bool:
    "Also 5.0, as in JSON Schema. bool is a subclass of int."
    return type(value) is int or (isinstance(value, float) and value.is_integer())


def _join(path: str, key: str) -> str:
    return f'{path}.{key}' if path else key
