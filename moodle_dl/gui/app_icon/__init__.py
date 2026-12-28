"""The icon of the program. scripts/make_app_icon.py makes the PNG files."""

import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

# Wayland finds the icon through a desktop file with this name.
DESKTOP_FILE_NAME = 'moodle-dl'
_WINDOWS_APP_ID = 'C0D3D3V.Moodle-DL'


def app_icon() -> QIcon:
    icon = QIcon()
    for path in sorted(Path(__file__).parent.glob('moodle-dl-*.png')):
        icon.addFile(str(path))
    return icon


def install_app_icon(app: QApplication) -> None:
    "Call it before the first window opens."
    app.setDesktopFileName(DESKTOP_FILE_NAME)
    if sys.platform == 'win32':
        import ctypes

        # Otherwise the task bar shows the icon of Python.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(_WINDOWS_APP_ID)
    app.setWindowIcon(app_icon())
