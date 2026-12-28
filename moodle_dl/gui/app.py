import sys

from PySide6.QtWidgets import QApplication

from moodle_dl.gui.app_icon import install_app_icon
from moodle_dl.gui.i18n import install_translators, load_language_choice
from moodle_dl.gui.main_window import MainWindow
from moodle_dl.gui.theme import install_theme
from moodle_dl.version import __version__


def create_app(opts):
    """Create the QApplication and show the main window."""
    app = QApplication(sys.argv)
    install_translators(app, load_language_choice(opts))
    app.setApplicationName('Moodle-DL')
    app.setApplicationVersion(__version__)
    app.setOrganizationName('Moodle-DL')
    install_app_icon(app)
    install_theme(app)

    window = MainWindow(opts)
    window.show()

    return app
