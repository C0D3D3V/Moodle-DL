"""Run every quality gate that CI runs, in the same order. Exit status 0 means the tree is green.

    uv run python scripts/ci.py            # all gates
    uv run python scripts/ci.py --fast     # skip the GUI tests and the translation check
    uv run python scripts/ci.py --fix      # let ruff fix and format first

GUI tests run on the Qt `offscreen` platform unless QT_QPA_PLATFORM is already set.
"""

import argparse
import os
import subprocess
import sys
import time


def gates(fast: bool, fix: bool):
    if fix:
        yield 'ruff format', ['ruff', 'format']
        yield 'ruff fix', ['ruff', 'check', '--fix']
    yield 'ruff check', ['ruff', 'check']
    yield 'ruff format --check', ['ruff', 'format', '--check']
    yield 'import layers', ['lint-imports']
    yield 'writing style', [sys.executable, 'scripts/check_style.py']
    if fast:
        yield 'tests (without GUI)', [sys.executable, '-m', 'pytest', '-q', '-m', 'not gui']
    else:
        yield 'tests', [sys.executable, '-m', 'pytest', '-q']
        yield 'translations', [sys.executable, 'scripts/check_translations.py']


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--fast', action='store_true', help='skip GUI tests and the translation check')
    parser.add_argument('--fix', action='store_true', help='run ruff with --fix and the formatter first')
    args = parser.parse_args()

    env = dict(os.environ)
    env.setdefault('QT_QPA_PLATFORM', 'offscreen')

    failed = []
    for name, command in gates(args.fast, args.fix):
        started = time.monotonic()
        print(f'==> {name}: {" ".join(command)}', flush=True)
        result = subprocess.run(command, env=env, check=False)
        seconds = time.monotonic() - started
        status = 'ok' if result.returncode == 0 else f'FAILED (exit {result.returncode})'
        print(f'<== {name}: {status} in {seconds:.1f}s\n', flush=True)
        if result.returncode != 0:
            failed.append(name)

    if failed:
        print('Failed gates: ' + ', '.join(failed))
        return 1
    print('All gates passed.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
