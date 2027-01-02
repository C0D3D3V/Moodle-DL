"""The flag --clean-quizzes-and-lessons. It asks nothing, so that it works in scripts."""

import logging

from moodle_dl.config import ConfigHelper
from moodle_dl.core.improving_pages import QUIZZES_AND_LESSONS, improve_old_pages
from moodle_dl.core.session import Session
from moodle_dl.types import MoodleDlOpts


def clean_quizzes_and_lessons(config: ConfigHelper, opts: MoodleDlOpts) -> None:
    result = improve_old_pages(Session(opts, config), QUIZZES_AND_LESSONS)
    logging.info('Saved quizzes and lessons: %d pages are clean now.', result.improved)
    if result.changed:
        logging.info('%d pages stay as they are, because their beginning or end was changed.', result.changed)
    if result.failed:
        logging.warning(
            '%d pages could not be changed. Perhaps they are open in another program or write protected. Close them and'
            ' try it again.',
            result.failed,
        )
    if result.missing:
        logging.info('%d pages are not on the disk any more.', result.missing)
