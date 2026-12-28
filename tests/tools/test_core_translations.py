"""The catalogs of the texts outside the GUI."""

import gettext

import pytest

from moodle_dl.language import LANGUAGES
from scripts import core_translations


def test_every_language_but_english_has_a_complete_catalog():
    assert {path.parent.parent.name for path in core_translations.po_files()} == set(LANGUAGES) - {'en'}
    assert core_translations.check(core_translations.extract_texts())


@pytest.fixture
def catalog():
    return core_translations.load(core_translations.po_files()[0])


def test_a_new_text_is_found(catalog):
    texts = core_translations.extract_texts()
    texts.add('A new text')

    assert core_translations.find_problems(catalog, texts) == ["not in the catalog: 'A new text'"]


@pytest.mark.parametrize(
    ('translation', 'problem'),
    [('', 'not translated'), ('Neu an: {befehl}.', 'other placeholders than in English')],
)
def test_an_empty_or_wrong_translation_is_found(catalog, translation, problem):
    text = 'If it never works, run {command} once. Then Moodle-DL stops trying.'
    catalog.get(text).string = translation

    assert core_translations.find_problems(catalog, core_translations.extract_texts()) == [f'{problem}: {text!r}']


def test_the_plural_forms_work():
    translations = gettext.translation('moodle_dl', core_translations.LOCALE_FOLDER, languages=['de'])

    assert translations.ngettext('{n} new file', '{n} new files', 1) == '{n} neue Datei'
    assert translations.ngettext('{n} new file', '{n} new files', 2) == '{n} neue Dateien'
