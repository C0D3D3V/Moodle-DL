import shutil
import sys

from PySide6.QtCore import QProcess, QProcessEnvironment, QUrl
from PySide6.QtGui import QDesktopServices

from moodle_dl.packaged_program import environment_for_other_programs, is_packaged


def open_link(url: str) -> None:
    """
    Use this and never QDesktopServices or setOpenExternalLinks(): on Linux they give the browser the environment of a
    package, and with the libraries in it the browser can fail.
    """
    opener = shutil.which('xdg-open')
    if not is_packaged() or not sys.platform.startswith('linux') or opener is None:
        QDesktopServices.openUrl(QUrl(url))
        return
    process = QProcess()
    process.setProgram(opener)
    process.setArguments([url])
    clean_environment = QProcessEnvironment()
    for name, value in environment_for_other_programs().items():
        clean_environment.insert(name, value)
    process.setProcessEnvironment(clean_environment)
    process.startDetached()
