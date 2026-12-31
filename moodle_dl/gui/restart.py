import os
import sys

from PySide6.QtCore import QProcess, QProcessEnvironment

from moodle_dl.packaged_program import environment_for_other_programs, path_of_program
from moodle_dl.run_options import leave_out_permissions


def start_moodle_dl_again() -> bool:
    """
    The same package in the same folder and with the same arguments, but without permissions. It outlives this program.
    @return: False if it could not be started
    """
    try:
        folder, program = os.getcwd(), path_of_program()
    except OSError:
        # The folder is gone.
        return False
    process = QProcess()
    # Not the running file: an AppImage lies in a folder that goes away with this program.
    process.setProgram(program)
    process.setArguments(leave_out_permissions(sys.argv[1:]))
    process.setWorkingDirectory(folder)
    environment = QProcessEnvironment()
    # Otherwise it would take itself for a part of this program.
    for name, value in environment_for_other_programs().items():
        environment.insert(name, value)
    process.setProcessEnvironment(environment)
    started = process.startDetached()
    # Some versions of PySide6 also give the number of the process.
    return started[0] if isinstance(started, tuple) else started
