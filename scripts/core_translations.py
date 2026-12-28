"""The catalogs of the texts outside the GUI, for example of the notifications (moodle_dl/locale).

    uv run python scripts/core_translations.py            # check: exit status 1 if a text is missing or a .mo is old
    uv run python scripts/core_translations.py --update   # take over new texts and compile the .mo files

A text is found if it is an argument of gettext(), ngettext(), pgettext(), npgettext() or N_(), also with an underscore
before the name. The .po files are for
translators, for example with Poedit. moodle-dl reads the .mo files, so both are committed. The texts of the GUI have
their own catalogs, see moodle_dl/gui/i18n/README.md.
"""

import argparse
import re
import sys
from io import BytesIO
from pathlib import Path

from babel.messages.catalog import Catalog, Message
from babel.messages.extract import extract_from_dir
from babel.messages.mofile import read_mo, write_mo
from babel.messages.pofile import read_po, write_po

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / 'moodle_dl'
LOCALE_FOLDER = PACKAGE / 'locale'
CATALOG = 'moodle_dl'
_FUNCTIONS = {
    'gettext': None,
    'ngettext': (1, 2),
    'pgettext': ((1, 'c'), 2),
    'npgettext': ((1, 'c'), 2, 3),
}
KEYWORDS = {'N_': None, **_FUNCTIONS, **{f'_{name}': arguments for name, arguments in _FUNCTIONS.items()}}
_PLACEHOLDER = re.compile(r'{\w*}')


def extract_texts() -> Catalog:
    catalog = Catalog(project='Moodle-DL')
    for file_name, _line, text, _comments, context in extract_from_dir(
        str(PACKAGE),
        method_map=[('**.py', 'python')],
        options_map={},
        keywords=KEYWORDS,
        directory_filter=lambda folder: Path(folder).name != 'gui' and not Path(folder).name.startswith('.'),
    ):
        # Without the line, the .po only changes when a text changes.
        catalog.add(text, locations=[(Path('moodle_dl', file_name).as_posix(), None)], context=context)
    return catalog


def po_files() -> list[Path]:
    return sorted(LOCALE_FOLDER.glob(f'*/LC_MESSAGES/{CATALOG}.po'))


def load(po_path: Path) -> Catalog:
    with po_path.open('rb') as po_file:
        return read_po(po_file, locale=po_path.parent.parent.name)


def compiled(catalog: Catalog) -> bytes:
    buffer = BytesIO()
    write_mo(buffer, catalog)
    return buffer.getvalue()


def _texts_in(mo_content: bytes) -> dict[tuple, tuple]:
    "Not the header, because it has the version of Babel."
    return {_key(message): tuple(_strings(message)) for message in read_mo(BytesIO(mo_content)) if message.id}


def _strings(message: Message) -> list[str]:
    return list(message.string) if isinstance(message.string, (tuple, list)) else [message.string or '']


def _key(message: Message) -> tuple:
    return message.context, tuple(message.id) if message.pluralizable else message.id


def find_problems(catalog: Catalog, texts: Catalog) -> list[str]:
    needed = {_key(message) for message in texts if message.id}
    present = {_key(message): message for message in catalog if message.id}
    problems = [f'not in the catalog: {key[1]!r}' for key in needed - present.keys()]
    problems += [f'not in the code any more: {key[1]!r}' for key in present.keys() - needed]
    for message in present.values():
        if message.fuzzy or not all(_strings(message)):
            problems.append(f'not translated: {message.id!r}')
            continue
        english = message.id[-1] if message.pluralizable else message.id
        if any(
            sorted(_PLACEHOLDER.findall(text)) != sorted(_PLACEHOLDER.findall(english)) for text in _strings(message)
        ):
            problems.append(f'other placeholders than in English: {message.id!r}')
    return sorted(problems)


def update(texts: Catalog) -> None:
    for po_path in po_files():
        catalog = load(po_path)
        # A guess from a similar text could be wrong without anybody noticing.
        catalog.update(texts, no_fuzzy_matching=True, update_creation_date=False)
        catalog.obsolete.clear()
        with po_path.open('wb') as po_file:
            write_po(po_file, catalog, width=120, omit_header=False, sort_output=True)
        po_path.with_suffix('.mo').write_bytes(compiled(load(po_path)))
        print(f'Updated {po_path.relative_to(ROOT)}')


def check(texts: Catalog) -> bool:
    "@return: Whether every catalog is complete"
    is_complete = bool(po_files())
    for po_path in po_files():
        catalog = load(po_path)
        problems = find_problems(catalog, texts)
        mo_path = po_path.with_suffix('.mo')
        if not mo_path.exists() or _texts_in(mo_path.read_bytes()) != _texts_in(compiled(catalog)):
            problems.append(f'{mo_path.name} is not compiled from this file')
        is_complete = is_complete and not problems
        print(f'{po_path.relative_to(ROOT)}: {"complete" if not problems else "problems"}')
        for problem in problems:
            print(f'  {problem}')
    if not is_complete:
        print('Run `python scripts/core_translations.py --update`, translate the empty texts, and run it again.')
    return is_complete


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--update', action='store_true', help='take over new texts and compile the .mo files')
    args = parser.parse_args()
    texts = extract_texts()
    if args.update:
        update(texts)
    return 0 if check(texts) else 1


if __name__ == '__main__':
    sys.exit(main())
