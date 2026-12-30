"""Check the writing style of prose: Markdown files and Python comments and docstrings.

Prose uses plain ASCII punctuation and no dashes as sentence punctuation (docs/code-guidelines.md):
no em or en dash, no ellipsis character, no curly quotes, and no `-` between words.
Code, string literals, Markdown code spans and fenced code blocks are not checked.

    uv run python scripts/check_style.py              # whole repository
    uv run python scripts/check_style.py FILE...      # only these files
"""

import ast
import io
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {
    '.git',
    '.venv',
    '.worktrees',
    '.ruff_cache',
    'node_modules',
    'plan',
    'log',
    'reference',
    'build',
    'dist',
}

TYPOGRAPHIC = {
    '–': 'en dash',
    '—': 'em dash',
    '…': 'ellipsis character (write ...)',
    '‘': 'curly quote',
    '’': 'curly quote',
    '“': 'curly quote',
    '”': 'curly quote',
}
SPACED_DASH = re.compile(r'(?<=[^\s|>-]) -{1,2} (?=[^\s|-])')
INLINE_CODE = re.compile(r'`[^`]*`')


def problems_in_text(text: str):
    for char, name in TYPOGRAPHIC.items():
        if char in text:
            yield name
    if SPACED_DASH.search(text):
        yield 'dash used as punctuation (rephrase, or use a colon, comma or parentheses)'


def markdown_prose(path: Path):
    in_fence = False
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), start=1):
        if line.lstrip().startswith(('```', '~~~')):
            in_fence = not in_fence
            continue
        if in_fence or line.startswith(('    ', '\t')) or line.lstrip().startswith('<!--'):
            continue
        yield number, INLINE_CODE.sub('', line)


def python_prose(path: Path):
    source = path.read_text(encoding='utf-8')
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            yield token.start[0], INLINE_CODE.sub('', token.string)
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            docstring = ast.get_docstring(node, clean=False)
            if docstring and node.body:
                first_line = node.body[0].lineno
                for offset, line in enumerate(docstring.splitlines()):
                    yield first_line + offset, INLINE_CODE.sub('', line)


def files_to_check(arguments):
    if arguments:
        return [Path(argument).resolve() for argument in arguments]
    return sorted(
        path
        for path in ROOT.rglob('*')
        if path.suffix in {'.md', '.py'} and not SKIP_DIRS.intersection(path.relative_to(ROOT).parts)
    )


def main() -> int:
    found = 0
    for path in files_to_check(sys.argv[1:]):
        if path.suffix not in {'.md', '.py'} or not path.is_file():
            continue
        lines = markdown_prose(path) if path.suffix == '.md' else python_prose(path)
        for number, text in lines:
            for problem in problems_in_text(text):
                found += 1
                print(f'{path.relative_to(ROOT)}:{number}: {problem}: {text.strip()[:100]}')
    if found:
        print(f'{found} style problem(s) in prose. See docs/code-guidelines.md "Writing style".')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
