import shutil
import sys

from PySide6.QtCore import QProcess, QProcessEnvironment, QUrl
from PySide6.QtGui import QDesktopServices

from moodle_dl.packaged_program import environment_for_other_programs


def open_link(url: str) -> bool:
    """
    Use this and never QDesktopServices or setOpenExternalLinks(): on Linux they give the browser the environment of a
    package, and with the libraries in it the browser can fail.
    """
    environment = environment_for_other_programs() if sys.platform.startswith('linux') else None
    opener = shutil.which('xdg-open')
    if environment is None or opener is None:
        return QDesktopServices.openUrl(QUrl(url))
    process = QProcess()
    process.setProgram(opener)
    process.setArguments([url])
    clean_environment = QProcessEnvironment()
    for name, value in environment.items():
        clean_environment.insert(name, value)
    process.setProcessEnvironment(clean_environment)
    result = process.startDetached()
    # Some versions of PySide6 return the process id too.
    return result[0] if isinstance(result, tuple) else result
