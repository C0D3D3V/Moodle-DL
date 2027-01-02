"""The flag --clean-quizzes-and-lessons. It asks nothing, so that it works in scripts."""

import logging

from moodle_dl.config import ConfigHelper
from moodle_dl.core.improving_pages import QUIZZES_AND_LESSONS, improve_old_pages
from moodle_dl.core.session import Session
from moodle_dl.types import MoodleDlOpts


def clean_quizzes_and_lessons(config: ConfigHelper, opts: MoodleDlOpts) -> None:
    result = improve_old_pages(Session(opts, config), QUIZZES_AND_LESSONS)
    _log(logging.INFO, result.improved, '1 saved page is clean now.', '%d saved pages are clean now.')
    if result.changed:
        _log(
            logging.INFO,
            result.changed,
            '1 page stays as it is, because its beginning or end was changed.',
            '%d pages stay as they are, because their beginning or end was changed.',
        )
    if result.failed:
        _log(
            logging.WARNING,
            result.failed,
            '1 page could not be changed. Perhaps it is open in another program or write protected. Close it and try it'
            ' again.',
            '%d pages could not be changed. Perhaps they are open in another program or write protected. Close them and'
            ' try it again.',
        )
    if result.missing:
        _log(
            logging.INFO,
            result.missing,
            '1 page is not on the disk any more.',
            '%d pages are not on the disk any more.',
        )


def _log(level: int, number: int, one: str, many: str) -> None:
    if number == 1:
        logging.log(level, one)
    else:
        logging.log(level, many, number)
