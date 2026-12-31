"""The pages of the program and their states. Needs neither Qt nor the texts of the design book."""

import json
from collections.abc import Collection
from pathlib import Path

STATES = Path(__file__).parent / 'states.json'


def pages_with_states() -> dict[str, dict[str, str]]:
    "For each page the names and titles of its states."
    return json.loads(STATES.read_text(encoding='utf-8'))


def all_states() -> set[str]:
    return {state for states in pages_with_states().values() for state in states}


def states_of(names: Collection[str]) -> set[str]:
    "@param names: Pages or single states. Raises ValueError with a list of all names if one is unknown."
    pages = pages_with_states()
    unknown = sorted(set(names) - pages.keys() - all_states())
    if unknown:
        lines = [f'  {page}: {", ".join(states)}' for page, states in pages.items()]
        raise ValueError('\n'.join([f'Unknown: {", ".join(unknown)}', 'Pages and their states:', *lines]))
    # The page "login" has a state with the same name, and the page is meant.
    return {state for name in names for state in pages.get(name, [name])}
