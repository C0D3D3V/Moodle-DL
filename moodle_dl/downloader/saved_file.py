"""Changes a file in place that an earlier run has saved."""

import hashlib
import os
import shutil
import sys

from moodle_dl.utils import PathTools as PT


class WriteProtectedError(PermissionError):
    pass


def path_for_access(absolute_path: str) -> str:
    "Without the prefix, Windows does not find files with a long path."
    if sys.platform == 'win32' and not absolute_path.startswith('\\\\'):
        return PT.LONG_PATH_PREFIX + absolute_path
    return absolute_path


def replace_content(path: str, content: bytes) -> None:
    """
    Replace the content atomically. Permissions and modification time stay, and a symbolic link stays a link.
    @param path: From path_for_access()
    @raise WriteProtectedError, OSError: The file is as before
    """
    path = os.path.realpath(path)
    old = os.stat(path)
    # Otherwise only the folder would decide whether the file can be replaced.
    if not os.access(path, os.W_OK):
        raise WriteProtectedError('It is write protected')
    # The name is the same in each run, so the file of an interrupted run does not stay.
    name = hashlib.sha1(os.fsencode(os.path.basename(path))).hexdigest()
    temporary_path = os.path.join(os.path.dirname(path), f'.moodle-dl-{name}.tmp')
    try:
        with open(temporary_path, 'wb') as file:
            file.write(content)
            PT.flush_to_disk(file)
        shutil.copymode(path, temporary_path)
        os.utime(temporary_path, ns=(old.st_atime_ns, old.st_mtime_ns))
        os.replace(temporary_path, path)
    except BaseException:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)
        raise
