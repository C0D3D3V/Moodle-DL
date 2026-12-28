import asyncio
import logging

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.mods.common import MoodleMod
from moodle_dl.moodle.remembered_answers import RememberedAnswers
from moodle_dl.moodle.request_helper import RequestHelper
from moodle_dl.moodle.saved_posts import SavedPosts
from moodle_dl.types import Course

from moodle_dl.moodle.mods.assign import AssignMod  # noqa: F401 isort:skip
from moodle_dl.moodle.mods.book import BookMod  # noqa: F401 isort:skip
from moodle_dl.moodle.mods.calendar import CalendarMod  # noqa: F401 isort:skip
from moodle_dl.moodle.mods.data import DataMod  # noqa: F401 isort:skip
from moodle_dl.moodle.mods.folder import FolderMod  # noqa: F401 isort:skip
from moodle_dl.moodle.mods.forum import ForumMod  # noqa: F401 isort:skip
from moodle_dl.moodle.mods.lesson import LessonMod  # noqa: F401 isort:skip
from moodle_dl.moodle.mods.page import PageMod  # noqa: F401 isort:skip
from moodle_dl.moodle.mods.quiz import QuizMod  # noqa: F401 isort:skip
from moodle_dl.moodle.mods.workshop import WorkshopMod  # noqa: F401 isort:skip

ALL_MODS = [Class for name, Class in globals().items() if name.endswith('Mod') and name != 'MoodleMod']


def get_all_mods_classes() -> list[MoodleMod]:
    return ALL_MODS


def get_all_mods(
    request_helper: RequestHelper,
    moodle_version: int,
    user_id: int,
    last_timestamps: dict[str, dict[int, int]],
    config: ConfigHelper,
    remembered_answers: RememberedAnswers,
    saved_posts: SavedPosts,
    is_full_sync: bool = False,
) -> list[MoodleMod]:
    result = []
    for mod in ALL_MODS:
        result.append(
            mod(
                request_helper,
                moodle_version,
                user_id,
                last_timestamps,
                config,
                remembered_answers,
                saved_posts,
                is_full_sync,
            )
        )
    return result


def log_extent_of_full_sync(mods: list[MoodleMod]) -> None:
    active_mods = [mod for mod in mods if mod.is_switched_on()]
    read_again = [mod.READ_AFTER_CHANGE for mod in active_mods if mod.READ_AFTER_CHANGE]
    left_out = [mod.LOGS_VIEW_IF_READ_AGAIN for mod in active_mods if mod.LOGS_VIEW_IF_READ_AGAIN]
    if read_again:
        logging.info('Full sync: all %s are read again. This can take several minutes', ' and '.join(read_again))
    else:
        logging.warning('Full sync: nothing is read again, because everything it covers is switched off')
    if left_out:
        logging.info(
            'Full sync: %s are still read only after a change, because reading them again could log a view',
            ' and '.join(left_out),
        )


async def fetch_mods_files(
    mods_to_fetch: list[MoodleMod], courses_to_load: list[Course], core_contents: dict[int, list[dict]]
) -> dict[str, dict]:
    "@return: Dictionary of all fetched files, indexed by mod name, then by courses, then module id"
    mods_results = await asyncio.gather(
        *[mod.fetch_mod_entries(courses_to_load, core_contents) for mod in mods_to_fetch]
    )
    result = {}
    for idx, mod in enumerate(mods_to_fetch):
        result[mod.MOD_NAME] = mods_results[idx]
    return result


def get_mod_plurals():
    result = {}
    for mod in ALL_MODS:
        result[mod.MOD_NAME] = mod.MOD_PLURAL_NAME
    return result
