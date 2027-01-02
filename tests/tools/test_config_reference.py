"""The reference of config.json and its JSON schema, which scripts/config_reference.py makes."""

import json
import re

import pytest

from moodle_dl.config_kinds import Fields, ListOf, MapOf, Nothing, OneOf, Option, Text, WholeNumber
from moodle_dl.config_schema import CHANNELS, CONFIG, COURSE_OPTIONS, OptionGroup, to_json_schema
from scripts import config_reference


@pytest.fixture
def copies(tmp_path, monkeypatch):
    for name in ('GUIDE', 'JSON_SCHEMA'):
        original = getattr(config_reference, name)
        copy = tmp_path / original.name
        copy.write_bytes(original.read_bytes())
        monkeypatch.setattr(config_reference, name, copy)
    return config_reference.GUIDE, config_reference.JSON_SCHEMA


def run(monkeypatch, *arguments) -> int:
    monkeypatch.setattr('sys.argv', ['config_reference.py', *arguments])
    return config_reference.main()


def test_an_old_file_is_found_and_written_anew(copies, monkeypatch, capsys):
    current = [path.read_text(encoding='utf-8') for path in copies]
    start = config_reference.START
    old_texts = (current[0].replace(start, f'{start}\n\nAn old line'), '{}')
    for path, old in zip(copies, old_texts, strict=True):
        path.write_text(old, encoding='utf-8')

        assert run(monkeypatch, '--check') == 1
        assert f'{path.name} is old' in capsys.readouterr().out
        assert run(monkeypatch) == 0

    assert [path.read_text(encoding='utf-8') for path in copies] == current
    assert run(monkeypatch, '--check') == 0


def test_a_guide_without_a_mark_is_not_changed(copies, monkeypatch):
    guide = copies[0]
    guide.write_text('My own text', encoding='utf-8')

    with pytest.raises(ValueError, match='must have this line once'):
        run(monkeypatch)

    assert guide.read_text(encoding='utf-8') == 'My own text'


def test_each_option_stands_in_the_reference():
    reference = '\n'.join(config_reference.write_reference())
    channels = [option for channel in CHANNELS.values() for option in channel.options]

    for option in (*CONFIG.options, *COURSE_OPTIONS.options, *channels):
        assert f'| `{option.key}` |' in reference
        assert option.text in reference
        assert option.more in reference
    for key in find_keys(to_json_schema()):
        assert f'| `{key}` |' in reference


def find_keys(schema) -> set[str]:
    if isinstance(schema, list):
        return {key for part in schema for key in find_keys(part)}
    if not isinstance(schema, dict):
        return set()
    return set(schema.get('properties', ())) | {key for part in schema.values() for key in find_keys(part)}


def test_options_inside_of_lists_and_choices_stand_in_the_reference(monkeypatch):
    size = Option('max_size', WholeNumber(1), 'In bytes.')
    rule = Fields(
        (Option('action', Text(), 'What happens.'), Option('limits', OneOf((Nothing(), Fields((size,)))), ''))
    )
    course = Fields((Option('rules', ListOf(rule), 'For this course.'),))
    group = OptionGroup('Invented', (Option('courses', MapOf(course), 'Each course.'),))
    monkeypatch.setattr(config_reference, 'GROUPS', (group,))

    blocks = list(config_reference.write_reference())

    assert [block for block in blocks if block.startswith('#')] == [
        '### Invented',
        '#### Options in each entry of `courses`',
        '#### Options in each entry of `courses.rules`',
        '#### Options in `courses.rules.limits`',
    ]
    assert '| `action` | a text |  | What happens. |' in blocks[5]
    assert '| `max_size` | a whole number above 0 |  | In bytes. |' in blocks[7]


def test_the_same_options_at_a_second_place_name_the_first_one(monkeypatch):
    rules = Option('rules', ListOf(Fields((Option('action', Text(), 'What happens.'),))), 'Rules.')
    courses = OptionGroup('Courses', (Option('courses', MapOf(Fields((rules,))), 'Each course.'),))
    monkeypatch.setattr(config_reference, 'GROUPS', (courses, OptionGroup('Content', (rules,))))

    blocks = list(config_reference.write_reference())

    assert blocks[-1] == '`rules` has the same options as `courses.rules`.'
    assert sum('| `action` |' in block for block in blocks) == 1


def test_no_cell_of_a_table_breaks_it():
    rows = [line for block in config_reference.write_reference() for line in block.splitlines() if line.startswith('|')]

    assert {row.count('|') for row in rows} == {5, 6}


def test_the_example_in_the_guide_is_valid():
    guide = config_reference.GUIDE.read_text(encoding='utf-8')
    example = json.loads(re.search(r'## Example\n.*?```json\n(.*?)```', guide, re.DOTALL)[1])

    assert CONFIG.find_problems(example) == []
    assert CONFIG.find_unknown_keys(example) == []


def test_the_links_of_the_reference_lead_somewhere():
    for target in re.findall(r'\]\(([^)]+)\)', '\n'.join(config_reference.write_reference())):
        file_name, _, anchor = target.partition('#')
        page = config_reference.GUIDE.parent / file_name if file_name else config_reference.GUIDE
        assert page.is_file(), target
        assert not anchor or anchor in find_anchors(page), target


def find_anchors(page) -> set[str]:
    titles = re.findall(r'^#+ (.+)$', page.read_text(encoding='utf-8'), re.M)
    return {re.sub(r'[^\w -]', '', title).strip().lower().replace(' ', '-') for title in titles}
