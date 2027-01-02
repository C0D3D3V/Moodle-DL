"""
The kinds of values that an option in config.json can have. They can contain each other. Each one knows in words what it
expects, finds what is wrong with a value, and describes itself as JSON Schema.
"""

import copy
import re
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum, auto
from functools import cached_property
from typing import Any

_LINK = re.compile(r'\[([^]]+)\]\([^)]+\)')


@dataclass(frozen=True)
class Problem:
    # Like options_of_courses.101.excluded_sections[0]
    path: str
    # Like "true or false"
    expected: str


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


@dataclass(frozen=True)
class Switch(_SimpleKind):
    expected = 'true or false'

    def _fits(self, value: Any) -> bool:
        return isinstance(value, bool)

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
        # bool is a subclass of int.
        return type(value) is int and value >= self.least

    def to_json_schema(self) -> dict[str, Any]:
        limit = {} if self.limit is None else {'maximum': self.limit}
        return {'type': 'integer', 'minimum': self.least, **limit}


@dataclass(frozen=True)
class Identifier(_SimpleKind):
    "A whole number, also as a text"

    expected = 'a whole number'
    expected_many = 'whole numbers'

    def _fits(self, value: Any) -> bool:
        return type(value) is int or (isinstance(value, str) and value.strip().isdecimal())

    def to_json_schema(self) -> dict[str, Any]:
        # The pattern only counts for a text.
        return {'type': ['integer', 'string'], 'pattern': r'^\s*[0-9]+\s*$'}


@dataclass(frozen=True)
class Text(_SimpleKind):
    # Empty if every text is allowed
    choices: tuple[str, ...] = ()

    expected_many = 'texts'

    @property
    def expected(self) -> str:
        if not self.choices:
            return 'a text'
        *others, last = (f'"{choice}"' for choice in self.choices)
        return f'{", ".join(others)} or {last}' if others else last

    def _fits(self, value: Any) -> bool:
        return isinstance(value, str) and (not self.choices or value in self.choices)

    def to_json_schema(self) -> dict[str, Any]:
        return {'type': 'string', **({'enum': list(self.choices)} if self.choices else {})}


@dataclass(frozen=True)
class Nothing(_SimpleKind):
    expected = 'null'

    def _fits(self, value: Any) -> bool:
        return value is None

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

    def find_unknown_keys(self, value: Any, path: str = '') -> list[str]:
        entries = value if isinstance(value, list) else []
        return [
            key for index, entry in enumerate(entries) for key in self.kind.find_unknown_keys(entry, f'{path}[{index}]')
        ]

    def to_json_schema(self) -> dict[str, Any]:
        return {'type': 'array', 'items': self.kind.to_json_schema()}


@dataclass(frozen=True)
class MapOf(Kind):
    "An object whose keys the user chooses, like the ids of courses"

    kind: Kind

    expected = 'an object'
    expected_many = 'objects'

    def find_problems(self, value: Any, path: str = '') -> list[Problem]:
        if not isinstance(value, dict):
            return [Problem(path, self.expected)]
        return [problem for key, entry in value.items() for problem in self.kind.find_problems(entry, _join(path, key))]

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
class Fields(Kind):
    "An object with fixed keys"

    options: tuple[Option, ...]
    # Another program defines further keys.
    has_foreign_keys: bool = field(default=False, kw_only=True)

    expected = 'an object'
    expected_many = 'objects'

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


def _join(path: str, key: str) -> str:
    return f'{path}.{key}' if path else key
