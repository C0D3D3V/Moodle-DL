import logging
import sys

from PySide6.QtWidgets import QApplication

from moodle_dl.gui.app_icon import install_app_icon
from moodle_dl.gui.garbage_collection import MainThreadCollector
from moodle_dl.gui.i18n import install_translators, load_language_choice
from moodle_dl.gui.main_window import MainWindow
from moodle_dl.gui.theme import install_theme
from moodle_dl.version import __version__


def register_moodledl_scheme() -> None:
    """Register the moodledl:// URL scheme so WebEngine routes it through acceptNavigationRequest."""
    try:
        from PySide6.QtWebEngineCore import QWebEngineUrlScheme

        scheme = QWebEngineUrlScheme(b"moodledl")
        scheme.setSyntax(QWebEngineUrlScheme.Syntax.Path)
        scheme.setFlags(QWebEngineUrlScheme.Flag.SecureScheme | QWebEngineUrlScheme.Flag.LocalAccessAllowed)
        QWebEngineUrlScheme.registerScheme(scheme)
    except ImportError:
        logging.debug('PySide6-WebEngine not available; moodledl:// scheme not registered')


def create_app(opts):
    """Create the QApplication and show the main window."""
    register_moodledl_scheme()
    app = QApplication(sys.argv)
    install_translators(app, load_language_choice(opts))
    app.setApplicationName('Moodle-DL')
    app.setApplicationVersion(__version__)
    app.setOrganizationName('Moodle-DL')
    install_app_icon(app)
    install_theme(app)
    MainThreadCollector(app)

    window = MainWindow(opts)
    window.show()

    return app
