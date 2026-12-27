from PySide6.QtCore import QSettings


def open_gui_settings() -> QSettings:
    "What the GUI remembers for the user on this computer, for example the language. Not part of config.json."
    return QSettings('Moodle-DL', 'Moodle-DL')
