"""GUI internationalization (i18n) support.

User-facing strings in the GUI are wrapped in ``self.tr(...)`` (inside ``QObject``
subclasses) or :func:`PySide6.QtCore.QCoreApplication.translate` (module level).
At startup :func:`install_translators` loads the compiled ``.qm`` catalog for the
selected language and installs it on the :class:`QApplication`.

Translation catalogs live next to this module as ``moodledl_<lang>.qm`` and are
generated from the matching ``.ts`` files (see ``moodle_dl/gui/i18n/README.md``).
"""

import logging
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtGui import QKeySequence

from moodle_dl.config import ConfigHelper
from moodle_dl.language import DEFAULT_LANGUAGE, LANGUAGES, SYSTEM_LANGUAGE, find_supported_language
from moodle_dl.types import MoodleDlOpts

_I18N_DIR = Path(__file__).parent
_CATALOG = 'moodledl'

# The choice in config.json and its label in the language picker. The names of the languages stay untranslated.
AVAILABLE_LANGUAGES = [(SYSTEM_LANGUAGE, 'System default'), *LANGUAGES.items()]

# QTranslator instances must outlive this function call, otherwise Qt drops them.
_translators = []
_locale_of_the_texts = QLocale(DEFAULT_LANGUAGE)


def load_language_choice(opts: MoodleDlOpts) -> str:
    "@return: SYSTEM_LANGUAGE if there is no readable config.json yet. The window reports what is wrong with it."
    config = ConfigHelper(opts)
    try:
        config.load()
    except ConfigHelper.NoConfigError:
        return SYSTEM_LANGUAGE
    return config.get_language_choice()


def language_of_system() -> str:
    "The language that the GUI shows if the user leaves the choice to the system."
    return find_supported_language(QLocale.system().uiLanguages()) or DEFAULT_LANGUAGE


def size_text(size_bytes: int) -> str:
    "For example 4.2 MB, written as usual in the language of the GUI."
    return QLocale().formattedDataSize(size_bytes, 1, QLocale.DataSizeFormat.DataSizeTraditionalFormat)


def locale_of_the_texts() -> QLocale:
    "For names such as those of the months. QLocale() is that of the system, which can have no translation."
    return _locale_of_the_texts


def key_text(key: str) -> str:
    "How the system names a key: Ctrl+A is written with the sign of the Cmd key on a Mac."
    return QKeySequence(key).toString(QKeySequence.SequenceFormat.NativeText)


def install_translators(app, language_choice: str) -> None:
    """Load and install the Qt and application translation catalogs on *app*.

    Must be called after the :class:`QApplication` exists. Only widgets that are
    created afterwards get the new language.
    """
    global _locale_of_the_texts
    for translator in _translators:
        app.removeTranslator(translator)
    _translators.clear()

    is_system = language_choice == SYSTEM_LANGUAGE
    # Numbers are written as in the region of the user, for example Austria.
    QLocale.setDefault(QLocale.system() if is_system else QLocale(language_choice))
    locale = QLocale(language_of_system() if is_system else language_choice)
    _locale_of_the_texts = locale

    # Qt's own catalog translates standard dialog buttons (OK/Cancel/Yes/No, ...).
    qt_translator = QTranslator(app)
    qt_path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if qt_translator.load(locale, 'qtbase', '_', qt_path):
        app.installTranslator(qt_translator)
        _translators.append(qt_translator)

    # Application catalog: moodledl_<lang>.qm next to this module.
    app_translator = QTranslator(app)
    if app_translator.load(locale, _CATALOG, '_', str(_I18N_DIR)):
        app.installTranslator(app_translator)
        _translators.append(app_translator)
    else:
        logging.debug('No GUI translation catalog found for locale %s', locale.name())
