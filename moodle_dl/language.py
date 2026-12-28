"""The language of the texts for the user. Works without Qt, so that every front end and every run can use it."""

import gettext
import os
import sys
from collections.abc import Iterable
from pathlib import Path

LANGUAGES = {'en': 'English', 'de': 'Deutsch'}
DEFAULT_LANGUAGE = 'en'
# The choice that follows the system
SYSTEM_LANGUAGE = 'system'

LOCALE_FOLDER = Path(__file__).parent / 'locale'
CATALOG = 'moodle_dl'


def N_(text: str) -> str:
    "Marks a text that is translated later, so that it gets into the catalogs."
    return text


def load_translations(language: str) -> gettext.NullTranslations:
    "@return: Has gettext(), ngettext(), pgettext() and npgettext(). Without a catalog they return the English text."
    return gettext.translation(CATALOG, LOCALE_FOLDER, languages=[language], fallback=True)


def find_supported_language(codes: Iterable[str]) -> str | None:
    "@param codes: For example de, de-AT or de_AT.UTF-8, the most wanted one first"
    for code in codes:
        language = code.replace('-', '_').partition('_')[0].partition('.')[0].strip().lower()
        if language in LANGUAGES:
            return language
    return None


def language_of_environment() -> str | None:
    "@return: None if the environment names no supported language, as in most runs of cron"
    if sys.platform == 'win32':
        return find_supported_language([_language_of_windows()])
    locale_name = next(
        (value for name in ('LC_ALL', 'LC_MESSAGES', 'LANG') if (value := os.environ.get(name, ''))),
        '',
    )
    if locale_name.partition('.')[0] in ('', 'C', 'POSIX'):
        return None
    return find_supported_language([*os.environ.get('LANGUAGE', '').split(':'), locale_name])


def _language_of_windows() -> str:
    import ctypes
    import locale

    return locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), '')
