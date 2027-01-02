"""The design guide (docs/gui-design.md) names what the program has. Whether a rule is right, only a review can say."""

import ast
import importlib
import inspect
import json
import pkgutil
import re
from pathlib import Path
from xml.etree import ElementTree

import pytest

pytest.importorskip('PySide6')

from PySide6 import QtWidgets  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402

from moodle_dl.gui import dialogs, i18n, widgets  # noqa: E402
from moodle_dl.gui.dialogs import confirm  # noqa: E402
from moodle_dl.gui.widgets import forms  # noqa: E402

pytestmark = pytest.mark.gui

ROOT = Path(__file__).resolve().parents[2]
GUIDE = (ROOT / 'docs' / 'gui-design.md').read_text(encoding='utf-8')
MOST_LINES = 300
# Parts of other components. Nobody chooses them for a page.
PARTS_OF_COMPONENTS = {
    'TextLabel',
    'LabelBesideAnIcon',
    'Explanation',
    'InfoButton',
    'MessageDialog',
    'set_button_look',
    'separator',
}
# These entries of states.json are not pages of the program.
WITHOUT_A_SECTION = {'focus', 'components', 'mails'}


def section(number: int) -> str:
    return re.search(rf'^## {number}\. .*?(?=^## |\Z)', GUIDE, re.MULTILINE | re.DOTALL)[0]


def public_names() -> dict[str, object]:
    "What the modules in gui/widgets/ and gui/dialogs/ define themselves"
    return {
        name: thing
        for package in (widgets, dialogs)
        for module in [
            package,
            *(
                importlib.import_module(f'{package.__name__}.{info.name}')
                for info in pkgutil.iter_modules(package.__path__)
            ),
        ]
        for name, thing in vars(module).items()
        if not name.startswith('_') and getattr(thing, '__module__', '') == module.__name__
    }


def components_of_the_program() -> set[str]:
    "Every widget, and the functions that build or open one"
    return {
        name
        for name, thing in public_names().items()
        if (inspect.isclass(thing) and issubclass(thing, QWidget))
        or (inspect.isfunction(thing) and thing.__module__ in (forms.__name__, confirm.__name__))
    }


def names_of_the_program() -> set[str]:
    "Every class, function and value in gui/, without loading the modules, because not all of them load everywhere"
    trees = [ast.parse(path.read_text(encoding='utf-8')) for path in (ROOT / 'moodle_dl' / 'gui').rglob('*.py')]
    nodes = [node for tree in trees for node in ast.walk(tree)]
    defined = {node.name for node in nodes if isinstance(node, (ast.ClassDef, ast.FunctionDef))}
    return defined | {node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}


def test_every_name_of_the_guide_exists_in_the_program():
    "Classes, functions and names in capital letters. Kinds and parameters are plain words."
    code = ' '.join(re.findall(r'`([^`\n]+)`', GUIDE))
    functions = set(re.findall(r'(\w+)\(\)', code)) - {'tr'}
    # Also the ones of a single word, if they stand alone
    names = re.findall(r'(?<![.\w])[A-Z][a-z]+[A-Z]\w+', code) + re.findall(r'`([A-Z][a-z]+)`', GUIDE)
    classes = {name for name in names if not hasattr(QtWidgets, name)}
    values = set(re.findall(r'\b[A-Z]+_[A-Z_]+\b', code))

    assert min(len(functions), len(classes), len(values)) >= 4
    assert (functions | classes | values) - names_of_the_program() == set()


def test_every_component_of_the_program_is_in_the_guide():
    named = set(re.findall(r'`(\w+)', GUIDE))

    missing = components_of_the_program() - named - PARTS_OF_COMPONENTS

    assert missing == set(), 'Add a line to section 4 of docs/gui-design.md, or list a part in this test'


def test_the_words_of_the_guide_are_those_of_the_program():
    catalog: dict[str, set[str]] = {}
    for message in ElementTree.parse(Path(i18n.__file__).parent / 'moodledl_de.ts').iter('message'):
        catalog.setdefault(message.findtext('source'), set()).add(message.findtext('translation'))
    rows = [
        [cell.strip() for cell in line.strip('|').split('|')]
        for line in section(5).splitlines()
        if line.startswith('|')
    ]
    words = [
        pair
        for english, german, _rule in rows[2:]
        for pair in zip(english.split(' / '), german.split(' / '), strict=True)
    ]

    assert len(words) > 30
    # One name for one thing, also if several pages have it.
    assert [(pair, catalog.get(pair[0])) for pair in words if catalog.get(pair[0]) != {pair[1]}] == []


def test_every_page_has_its_section():
    pages = json.loads((ROOT / 'scripts' / 'gui_pictures' / 'states.json').read_text(encoding='utf-8')).keys()

    sections = re.findall(r'^### .+ \(`(.+)`\)$', section(6), re.MULTILINE)

    assert sorted(sections) == sorted(pages - WITHOUT_A_SECTION)


def test_the_guide_can_be_read_in_one_go():
    assert len(GUIDE.splitlines()) <= MOST_LINES, 'Shorten it, or give the rules of the pages a file of their own'
