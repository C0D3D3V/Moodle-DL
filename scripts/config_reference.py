"""Write what is known about the options of config.json into the files that are made from moodle_dl/config_schema.py:

- the reference in docs/user/configuration.md, between its two marks
- docs/config.schema.json, with which an editor can check a config.json

    uv run python scripts/config_reference.py            # write both
    uv run python scripts/config_reference.py --check    # exit status 1 if one of them is old
"""

import argparse
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from moodle_dl.config_kinds import Fields, Kind, ListOf, MapOf, OneOf, Option, Switch, WholeNumber
from moodle_dl.config_schema import GROUPS, to_json_schema

DOCS = Path(__file__).resolve().parent.parent / 'docs'
GUIDE = DOCS / 'user' / 'configuration.md'
JSON_SCHEMA = DOCS / 'config.schema.json'
START = (
    '<!-- The reference starts here. scripts/config_reference.py makes it, so change moodle_dl/config_schema.py. -->'
)
END = '<!-- The reference ends here. -->'


def write_reference() -> Iterator[str]:
    "@return: The blocks of the reference in Markdown"
    described: dict[int, tuple[str, ...]] = {}
    for group in GROUPS:
        yield f'### {group.title}'
        if group.intro:
            yield group.intro
        yield from _describe_with_inner_options(group.options, described)


def _describe_with_inner_options(
    options: tuple[Option, ...], described: dict[int, tuple[str, ...]], path: tuple[str, ...] = ()
) -> Iterator[str]:
    "@param described: The path of the object whose options were described, by the id of each option"
    yield from _describe(options)
    described.update((id(option), path) for option in options)
    for option in options:
        inner = _inner_options(option.kind)
        inner_path = (*path, option.key)
        if all(id(inner_option) in described for inner_option in inner):
            # Empty for paused channels, which have the options of the whole file. Their text says it.
            if inner and (first_path := described[id(inner[0])]):
                yield f'`{".".join(inner_path)}` has the same options as `{".".join(first_path)}`.'
            continue
        place = 'in each entry of' if isinstance(option.kind, (ListOf, MapOf)) else 'in'
        yield f'#### Options {place} `{".".join(inner_path)}`'
        yield from _describe_with_inner_options(inner, described, inner_path)


def _inner_options(kind: Kind) -> tuple[Option, ...]:
    if isinstance(kind, Fields):
        return kind.options
    if isinstance(kind, (ListOf, MapOf)):
        return _inner_options(kind.kind)
    if isinstance(kind, OneOf):
        return tuple(option for part in kind.kinds for option in _inner_options(part))
    return ()


def _describe(options: tuple[Option, ...]) -> Iterator[str]:
    has_versions = any(option.since for option in options)
    columns = ['Key', 'Value', 'Default', *(['Since'] if has_versions else []), 'What it does']
    rows = [columns, ['---'] * len(columns)]
    for option in options:
        since = [option.since] if has_versions else []
        rows.append([f'`{option.key}`', _values(option), _default(option), *since, _text(option)])
    yield '\n'.join(f'| {" | ".join(row)} |' for row in rows)
    for option in options:
        if option.more:
            yield f'**`{option.key}`:** {option.more}'


def _values(option: Option) -> str:
    kind = option.kind
    if isinstance(kind, Switch):
        return '`true`, `false`'
    if isinstance(kind, WholeNumber) and kind.limit is not None:
        return f'{kind.expected}, at most {kind.limit}'
    return kind.expected


def _default(option: Option) -> str:
    if option.default_in_words:
        return option.default_in_words
    if option.is_required:
        return 'must be there'
    return '' if option.default is None else f'`{json.dumps(option.default)}`'


def _text(option: Option) -> str:
    sentences = [option.text]
    if option.is_secret:
        sentences.append('Secret: never show it to anybody.')
    if option.has_flag:
        flag = f'--{option.key.replace("_", "-")}'
        flags = [flag, flag.replace('--', '--no-', 1)] if isinstance(option.kind, Switch) else [flag]
        sentences.append(f'Flag: {", ".join(f"`{name}`" for name in flags)}.')
    return ' '.join(sentences)


def put_into_guide(guide: str) -> str:
    "@raise ValueError: The guide lacks a mark."
    before, _, rest = _partition(guide, START)
    _, _, after = _partition(rest, END)
    reference = '\n\n'.join(write_reference())
    return f'{before}{START}\n\n{reference}\n\n{END}{after}'


def _partition(text: str, mark: str) -> tuple[str, str, str]:
    if text.count(mark) != 1:
        raise ValueError(f'{GUIDE.name} must have this line once: {mark}')
    return text.partition(mark)


def write_json_schema() -> str:
    schema: dict[str, Any] = to_json_schema()
    return json.dumps(schema, indent=2) + '\n'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--check', action='store_true', help='change nothing, only look whether the files are current')
    args = parser.parse_args()

    wanted = {GUIDE: put_into_guide(GUIDE.read_text(encoding='utf-8')), JSON_SCHEMA: write_json_schema()}
    old = [path for path, text in wanted.items() if not path.is_file() or path.read_text(encoding='utf-8') != text]
    if args.check:
        for path in old:
            print(f'{path.name} is old. Run: uv run python scripts/config_reference.py')
        return 1 if old else 0
    for path in old:
        path.write_text(wanted[path], encoding='utf-8', newline='\n')
        print(f'{path} was written.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
