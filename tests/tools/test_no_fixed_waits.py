"""Tests wait for an event, never for a fixed time (docs/testing.md). A place that needs one says why."""

import ast
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
FIXED_WAITS = {'time.sleep', 'asyncio.sleep', 'qtbot.wait', 'QTest.qWait'}
# Followed by the reason, in the line of the call
ALLOWED = '# fixed wait:'


def fixed_waits(source: str) -> list[int]:
    lines = source.splitlines()
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and ast.unparse(node.func) in FIXED_WAITS
        # That only gives other tasks a turn.
        and ast.unparse(node) != 'asyncio.sleep(0)'
        and ALLOWED not in lines[node.lineno - 1]
    ]


def test_no_test_waits_for_a_fixed_time():
    found = {
        f'{path.relative_to(TESTS)}:{line}'
        for path in TESTS.rglob('*.py')
        if path.name != 'waiting.py'
        for line in fixed_waits(path.read_text(encoding='utf-8'))
    }

    assert found == set(), 'Use tests/waiting.py, qtbot.waitUntil() or let_qt_finish(), see docs/testing.md'


def test_a_fixed_wait_is_found_unless_it_has_a_reason():
    assert fixed_waits(
        'time.sleep(1)\nasyncio.sleep(0)\nqtbot.wait(5)  # fixed wait: no event\nevent.wait(5)\nqtbot.wait(5)'
    ) == [1, 5]
