"""A run whose output nobody can see, for example of a program without a console, writes to a log file instead."""

import io
import logging
import os
import sys
import threading
from pathlib import Path

from moodle_dl.error_text import describe_traceback
from moodle_dl.logging_setup import LOG_FILE_NAME
from moodle_dl.packaged_program import is_packaged
from moodle_dl.types import MoodleDlOpts


class LostOutput(io.TextIOBase):
    "Takes the place of a missing stream. A file on os.devnull would say on Windows that it is a terminal."

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        return len(text)


def replace_missing_output() -> None:
    "sys.stdout and sys.stderr are None on Windows if a program has no console, and many libraries can not handle that."
    if sys.stdout is None:
        sys.stdout = LostOutput()
    if sys.stderr is None:
        sys.stderr = LostOutput()


def is_output_lost(is_gui: bool) -> bool:
    "macOS and Linux give a program that starts with a double click an output, but the user never finds it."
    return isinstance(sys.stderr, LostOutput) or (is_gui and is_packaged() and not sys.stderr.isatty())


def log_to_file_instead(opts: MoodleDlOpts) -> None:
    "Call it before setup_logger(). The log goes to a folder of the user if the chosen one can not be written."
    folder = find_log_folder(opts.log_file_path)
    opts.log_to_file = folder is not None
    opts.log_file_path = folder or opts.log_file_path
    sys.excepthook = lambda _type, error, _traceback: _log_uncaught(error)
    threading.excepthook = lambda details: _log_uncaught(details.exc_value)


def find_log_folder(wanted_folder: str | None = None) -> str | None:
    if wanted_folder is not None and _can_write_log_in(wanted_folder):
        return wanted_folder
    folder = _log_folder_of_user()
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError:
        return None
    return str(folder) if _can_write_log_in(str(folder)) else None


def _log_uncaught(error: BaseException | None) -> None:
    if error is not None and not isinstance(error, KeyboardInterrupt | SystemExit):
        logging.error('Unexpected error:\n%s', describe_traceback(error))


def _can_write_log_in(folder: str) -> bool:
    try:
        with open(os.path.join(folder, LOG_FILE_NAME), 'a', encoding='utf-8'):
            return True
    except OSError:
        return False


def _log_folder_of_user() -> Path:
    home = Path(os.path.expanduser('~'))
    if sys.platform == 'win32':
        return Path(os.environ.get('LOCALAPPDATA') or home / 'AppData' / 'Local') / 'Moodle-DL'
    if sys.platform == 'darwin':
        return home / 'Library' / 'Logs' / 'Moodle-DL'
    return Path(os.environ.get('XDG_STATE_HOME') or home / '.local' / 'state') / 'moodle-dl'
