from PySide6.QtCore import QSettings

from moodle_dl.core.login_ways import LoginWay

_LAST_LOGIN = 'login/last_way'


def open_gui_settings() -> QSettings:
    "What the GUI remembers on this computer, for example the size of the window. Not part of config.json."
    return QSettings('Moodle-DL', 'Moodle-DL')


def remember_login_way(host: str, way: LoginWay, provider_id: int = 0) -> None:
    open_gui_settings().setValue(_LAST_LOGIN, [host, way.value, str(provider_id)])


def last_login_way(host: str) -> tuple[LoginWay | None, int]:
    "@return: The way of the last login at this Moodle, and the id of the provider. None if nobody knows it"
    saved = open_gui_settings().value(_LAST_LOGIN)
    if not isinstance(saved, list) or len(saved) != 3 or saved[0] != host:
        return None, 0
    way = next((way for way in LoginWay if way.value == saved[1]), None)
    return way, int(saved[2]) if str(saved[2]).isdecimal() else 0
