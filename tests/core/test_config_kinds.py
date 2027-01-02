"""What each kind of option accepts, also if kinds contain each other."""

import pytest

from moodle_dl.config_kinds import (
    Fields,
    Identifier,
    ListOf,
    MapOf,
    Nothing,
    OneOf,
    Option,
    Problem,
    Switch,
    Text,
    WholeNumber,
)

RULE = Fields(
    (
        Option('action', Text(('download', 'leave out')), 'What happens.', is_required=True),
        Option('max_size', WholeNumber(1), 'In bytes, see [sizes](sizes.md).'),
    )
)
RULES = Option('rules', ListOf(RULE), 'The **rules**.', [])
SCHEMA = Fields((RULES, Option('courses', MapOf(Fields((RULES,))), 'One entry for each course.', {})))
EVERY_VALUE = [None, True, 1, 0, -1, 1.0, '', 'a', '1', [], [1], ['a'], {}, {'a': 1}]


@pytest.mark.parametrize(
    ('kind', 'accepted', 'expected'),
    [
        (Switch(), [True], 'true or false'),
        (WholeNumber(), [1, 0, 1.0], 'a whole number from 0'),
        (WholeNumber(1), [1, 1.0], 'a whole number above 0'),
        (Identifier(), [1, 0, -1, 1.0, '1'], 'a whole number'),
        (Text(), ['', 'a', '1'], 'a text'),
        (Text(('a', 'b', 'c')), ['a'], '"a", "b" or "c"'),
        (OneOf((Text(('a',)), Nothing())), [None, 'a'], '"a" or null'),
        (ListOf(WholeNumber()), [[], [1]], 'a list of whole numbers'),
        (ListOf(Text(), 'servers'), [[], ['a']], 'a list of servers'),
        (MapOf(WholeNumber()), [{}, {'a': 1}], 'an object'),
        (Fields((Option('a', Switch(), 'A switch.'),)), [{}], 'an object'),
    ],
)
def test_a_kind_accepts_only_its_own_values(kind, accepted, expected):
    # repr(), because 1 == True
    assert [repr(value) for value in EVERY_VALUE if kind.accepts(value)] == [
        repr(value) for value in EVERY_VALUE if repr(value) in map(repr, accepted)
    ]
    assert kind.expected == expected


def test_a_number_above_the_limit_is_no_problem():
    kind = WholeNumber(1, limit=50)

    assert kind.accepts(60)
    assert kind.to_json_schema() == {'type': 'integer', 'minimum': 1, 'maximum': 50}


def test_a_problem_names_the_place_and_what_is_expected():
    wrong = {
        'rules': [{'action': 'leave out'}, {'max_size': 'big'}],
        'courses': {'101': {'rules': [{'action': 'maybe'}]}, '102': []},
    }

    assert SCHEMA.find_problems(wrong) == [
        Problem('rules[1].action', '"download" or "leave out"'),
        Problem('rules[1].max_size', 'a whole number above 0'),
        Problem('courses.101.rules[0].action', '"download" or "leave out"'),
        Problem('courses.102', 'an object'),
    ]


def test_unknown_keys_are_no_problem_but_can_be_listed():
    settings = {
        'ruels': [],
        'rules': [{'action': 'download', 'max_szie': 1}],
        'courses': {'101': {'rules': [], 'name': 'x'}},
    }

    assert SCHEMA.find_problems(settings) == []
    assert SCHEMA.find_unknown_keys(settings) == ['ruels', 'rules[0].max_szie', 'courses.101.name']


@pytest.mark.parametrize('damaged', EVERY_VALUE)
def test_damaged_values_have_no_unknown_keys_to_list(damaged):
    assert SCHEMA.find_unknown_keys({'rules': damaged, 'courses': damaged}) == []


def test_keys_of_another_program_are_not_unknown():
    options = Fields((Option('path', Text(), 'A path.'),), has_foreign_keys=True)

    assert options.find_unknown_keys({'noplaylist': True}) == []


def test_a_default_can_be_changed_without_changing_the_schema():
    SCHEMA.default_of('rules').append('x')

    assert SCHEMA.default_of('rules') == []


def test_the_json_schema_describes_nested_options_in_plain_text():
    rule = {
        'type': 'object',
        'properties': {
            'action': {'type': 'string', 'enum': ['download', 'leave out'], 'description': 'What happens.'},
            'max_size': {'type': 'integer', 'minimum': 1, 'description': 'In bytes, see sizes.'},
        },
        'required': ['action'],
    }
    rules = {'type': 'array', 'items': rule, 'description': 'The rules.', 'default': []}

    assert SCHEMA.to_json_schema()['properties'] == {
        'rules': rules,
        'courses': {
            'type': 'object',
            'additionalProperties': {'type': 'object', 'properties': {'rules': rules}},
            'description': 'One entry for each course.',
            'default': {},
        },
    }
