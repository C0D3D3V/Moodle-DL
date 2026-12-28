from PySide6.QtCore import QSettings


def open_gui_settings() -> QSettings:
    "What the GUI remembers on this computer, for example the size of the window. Not part of config.json."
    return QSettings('Moodle-DL', 'Moodle-DL')
