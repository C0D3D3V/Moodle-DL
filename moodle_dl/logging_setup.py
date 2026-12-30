import logging
import sys
import warnings
from logging.handlers import RotatingFileHandler
from typing import Any

import colorlog
import urllib3

from moodle_dl.bundled_tools import find_ffmpeg, warn_about_ffmpeg_in_current_folder
from moodle_dl.censoring import censor
from moodle_dl.error_text import describe_address
from moodle_dl.packaged_program import is_packaged
from moodle_dl.part_for_videos import log_unusable_update, version_in_use
from moodle_dl.types import MoodleDlOpts
from moodle_dl.utils import PathTools as PT
from moodle_dl.utils import check_debug
from moodle_dl.version import __version__

LOG_FILE_NAME = 'MoodleDL.log'

_LIBRARY_LOGGERS = ('requests', 'urllib3', 'asyncio')
_DETAILED_FORMAT = '%(asctime)s  %(levelname)s  {%(module)s}  %(message)s'
_DETAILED_DATE_FORMAT = '%Y-%m-%d %H:%M:%S'


class CensoringFormatter(logging.Formatter):
    "Wraps a formatter and removes the secrets registered with register_secret() from its output."

    def __init__(self, formatter: logging.Formatter):
        super().__init__()
        self._formatter = formatter

    def format(self, record: logging.LogRecord) -> str:
        return censor(self._formatter.format(record))


class _UnreadableHeadersFilter(logging.Filter):
    "urllib3 quotes all headers after a broken one, also new cookies, and shows them a second time in the traceback."

    def filter(self, record: logging.LogRecord) -> bool:
        if str(record.msg).startswith('Failed to parse headers'):
            address = record.args[0] if isinstance(record.args, tuple) and record.args else ''
            record.msg = 'Some headers in the answer of %s can not be read'
            record.args = (describe_address(str(address)),)
            record.exc_info = record.exc_text = None
        return True


_unreadable_headers_filter = _UnreadableHeadersFilter()


class ConsoleHandler(logging.StreamHandler):
    "The handler that set_log_verbosity() formats."


class ReRaiseOnError(logging.StreamHandler):
    "A logging-handler class which allows the exception-catcher of i.e. PyCharm to intervene"

    def emit(self, record):
        if hasattr(record, 'exception'):
            raise record.exception


def setup_logger(opts: MoodleDlOpts) -> None:
    app_log = logging.getLogger()
    logging.getLogger('urllib3.connection').addFilter(_unreadable_headers_filter)
    app_log.addHandler(ConsoleHandler())
    if opts.log_to_file:
        add_log_file(opts.log_file_path)
    set_log_verbosity(opts)

    if check_debug():
        logging.info('Debug-Mode detected. Errors will be re-risen.')
        app_log.addHandler(ReRaiseOnError())


def add_log_file(folder: str) -> None:
    file_log_handler = RotatingFileHandler(
        PT.make_path(folder, LOG_FILE_NAME),
        mode='a',
        maxBytes=1 * 1024 * 1024,
        backupCount=2,
        encoding='utf-8',
    )
    file_log_handler.setFormatter(CensoringFormatter(logging.Formatter(_DETAILED_FORMAT, _DETAILED_DATE_FORMAT)))
    logging.getLogger().addHandler(file_log_handler)


def path_of_log_file() -> str | None:
    "None if this run has no log file."
    handlers = logging.getLogger().handlers
    return next((handler.baseFilename for handler in handlers if isinstance(handler, RotatingFileHandler)), None)


def set_log_verbosity(opts: MoodleDlOpts) -> None:
    "Apply opts.quiet and opts.verbose. Can be called again when the options change."
    app_log = logging.getLogger()
    if opts.quiet:
        app_log.setLevel(logging.ERROR)
    elif opts.verbose:
        app_log.setLevel(logging.DEBUG)
    else:
        app_log.setLevel(logging.INFO)

    if sys.stdout.isatty() and not opts.verbose:
        formatter = colorlog.ColoredFormatter('%(log_color)s%(asctime)s %(message)s', '%H:%M:%S')
    else:
        formatter = colorlog.ColoredFormatter('%(log_color)s' + _DETAILED_FORMAT, _DETAILED_DATE_FORMAT)
    for handler in app_log.handlers:
        if isinstance(handler, ConsoleHandler):
            handler.setFormatter(CensoringFormatter(formatter))

    for name in _LIBRARY_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET if opts.verbose else logging.WARNING)
    warnings.simplefilter('default' if opts.verbose else 'ignore', urllib3.exceptions.HTTPWarning)


def log_environment(yt_dlp_options: dict[str, Any]) -> None:
    logging.debug('moodle-dl version: %s', __version__)
    logging.debug('python version: %s', '.'.join(map(str, sys.version_info[:3])))
    logging.debug('yt-dlp version: %s', version_in_use() or 'unknown')
    if is_packaged():
        log_unusable_update()
    ffmpeg = find_ffmpeg(yt_dlp_options)
    is_configured = yt_dlp_options.get('ffmpeg_location') is not None
    source = ' (from yt_dlp_options)' if is_configured else ''
    logging.debug('ffmpeg: %s%s', ffmpeg.program or 'not found', source)
    warn_about_ffmpeg_in_current_folder(ffmpeg)
