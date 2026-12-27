import logging
import sys
import warnings
from logging.handlers import RotatingFileHandler
from shutil import which
from typing import Any, Set

import colorlog
import urllib3

from moodle_dl.types import MoodleDlOpts
from moodle_dl.utils import PathTools as PT
from moodle_dl.utils import check_debug
from moodle_dl.version import __version__

_LIBRARY_LOGGERS = ('requests', 'urllib3', 'asyncio')
_DETAILED_FORMAT = '%(asctime)s  %(levelname)s  {%(module)s}  %(message)s'
_DETAILED_DATE_FORMAT = '%Y-%m-%d %H:%M:%S'

# Shorter texts are no real secrets, and replacing them would garble the log.
_MIN_SECRET_LENGTH = 8

_secrets: Set[str] = set()


def censor_in_logs(secret: str) -> None:
    "Replace this text in everything that is logged from now on, also by libraries that log request URLs."
    if len(secret) >= _MIN_SECRET_LENGTH:
        _secrets.add(secret)


def censor(text: str) -> str:
    # Longest first, so that a secret that contains another one is replaced as a whole.
    for secret in sorted(_secrets, key=len, reverse=True):
        text = text.replace(secret, '[censored]')
    return text


def censor_nested(value: Any) -> Any:
    "Censor every text in nested dicts and lists, for example in a Sentry event."
    if isinstance(value, str):
        return censor(value)
    if isinstance(value, dict):
        return {key: censor_nested(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [censor_nested(item) for item in value]
    return value


class CensoringFormatter(logging.Formatter):
    "Wraps a formatter and removes the secrets registered with censor_in_logs() from its output."

    def __init__(self, formatter: logging.Formatter):
        super().__init__()
        self._formatter = formatter

    def format(self, record: logging.LogRecord) -> str:
        return censor(self._formatter.format(record))


class ConsoleHandler(logging.StreamHandler):
    "The handler that set_log_verbosity() formats."


class ReRaiseOnError(logging.StreamHandler):
    "A logging-handler class which allows the exception-catcher of i.e. PyCharm to intervene"

    def emit(self, record):
        if hasattr(record, 'exception'):
            raise record.exception


def setup_logger(opts: MoodleDlOpts) -> None:
    app_log = logging.getLogger()
    app_log.addHandler(ConsoleHandler())
    if opts.log_to_file:
        file_log_handler = RotatingFileHandler(
            PT.make_path(opts.log_file_path, 'MoodleDL.log'),
            mode='a',
            maxBytes=1 * 1024 * 1024,
            backupCount=2,
            encoding='utf-8',
        )
        file_log_handler.setFormatter(CensoringFormatter(logging.Formatter(_DETAILED_FORMAT, _DETAILED_DATE_FORMAT)))
        app_log.addHandler(file_log_handler)
    set_log_verbosity(opts)

    if check_debug():
        logging.info('Debug-Mode detected. Errors will be re-risen.')
        app_log.addHandler(ReRaiseOnError())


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


def log_environment() -> None:
    logging.debug('moodle-dl version: %s', __version__)
    logging.debug('python version: %s', '.'.join(map(str, sys.version_info[:3])))
    logging.debug('Is ffmpeg available: %s', which('ffmpeg') is not None)
