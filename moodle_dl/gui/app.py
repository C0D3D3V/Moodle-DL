import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from moodle_dl.gui.app_icon import install_app_icon
from moodle_dl.gui.desktop_window import DesktopWindow, tell_that_no_window_answers
from moodle_dl.gui.folder_memory import FolderMemory
from moodle_dl.gui.i18n import install_translators, load_language_choice
from moodle_dl.gui.main_window import MainWindow
from moodle_dl.gui.one_window import Window, WindowOfAFolder, bring_to_front
from moodle_dl.gui.theme import install_theme
from moodle_dl.language import SYSTEM_LANGUAGE
from moodle_dl.version import __version__


def create_app(opts) -> tuple[QApplication, MainWindow] | None:
    """
    Create the QApplication and show the main window. Without a folder in `opts` the window finds it by itself.
    @return: The caller must hold the window until the end, because Python deletes an open window that nobody holds.
        None if there is nothing to do, because the window of the folder is already open.
    """
    app = QApplication(sys.argv)
    install_translators(app, SYSTEM_LANGUAGE if opts.path is None else load_language_choice(opts))
    app.setApplicationName('Moodle-DL')
    app.setApplicationVersion(__version__)
    app.setOrganizationName('Moodle-DL')
    install_app_icon(app)
    install_theme(app)

    place = WindowOfAFolder()
    if opts.path is None:
        memory = FolderMemory()
        last = memory.last()
        whose_window = place.take(Path(last.path) if last else None)
        if whose_window is not Window.THIS_ONE:
            if whose_window is Window.DOES_NOT_ANSWER:
                tell_that_no_window_answers(None)
            return None
        window = DesktopWindow(opts, memory, place)
    else:
        window = MainWindow(opts)
        # A start from the terminal always opens a window, also if there is one.
        place.take_if_free(Path(opts.path))
        place.answer_calls(lambda: bring_to_front(window))
    place.setParent(window)
    window.closing.connect(place.leave)
    window.stays_open.connect(lambda: place.take_if_free(Path(window.opts.path)))
    window.show()

    return app, window
