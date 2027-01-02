import logging

from moodle_dl.config import ConfigHelper
from moodle_dl.file_naming import FileNaming
from moodle_dl.http_connections import gather_or_cancel
from moodle_dl.moodle.former_addresses import FormerAddresses
from moodle_dl.moodle.mods.assign import AssignMod
from moodle_dl.moodle.mods.book import BookMod
from moodle_dl.moodle.mods.calendar import CalendarMod
from moodle_dl.moodle.mods.common import MoodleMod
from moodle_dl.moodle.mods.data import DataMod
from moodle_dl.moodle.mods.folder import FolderMod
from moodle_dl.moodle.mods.forum import ForumMod
from moodle_dl.moodle.mods.imscp import ImscpMod
from moodle_dl.moodle.mods.lesson import LessonMod
from moodle_dl.moodle.mods.page import PageMod
from moodle_dl.moodle.mods.quiz import QuizMod
from moodle_dl.moodle.mods.workshop import WorkshopMod
from moodle_dl.moodle.remembered_answers import RememberedAnswers
from moodle_dl.moodle.request_helper import RequestHelper
from moodle_dl.moodle.saved_posts import SavedPosts
from moodle_dl.moodle.wanted_activities import WantedActivities
from moodle_dl.types import Course, File

ALL_MODS = [
    AssignMod,
    BookMod,
    CalendarMod,
    DataMod,
    FolderMod,
    ForumMod,
    ImscpMod,
    LessonMod,
    PageMod,
    QuizMod,
    WorkshopMod,
]


def get_all_mods(
    request_helper: RequestHelper,
    moodle_version: int,
    user_id: int,
    last_timestamps: dict[str, dict[int, int]],
    config: ConfigHelper,
    remembered_answers: RememberedAnswers,
    saved_posts: SavedPosts,
    naming: FileNaming,
    former_addresses: FormerAddresses,
    wanted_activities: WantedActivities,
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
                naming,
                former_addresses,
                wanted_activities,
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
    if not courses_to_load:
        # For an empty list, Moodle answers with the activities of every course of the user, also of unticked ones.
        return {mod.MOD_NAME: {} for mod in mods_to_fetch}
    mods_results = await gather_or_cancel(
        *[mod.fetch_mod_entries(courses_to_load, core_contents) for mod in mods_to_fetch]
    )
    result = {}
    for idx, mod in enumerate(mods_to_fetch):
        result[mod.MOD_NAME] = mods_results[idx]
    return result


def belongs_to_a_switched_off_option(config: ConfigHelper, course_id: int, stored_file: File) -> bool:
    "Whether a sync no longer lists this file of the archive, see MoodleMod.is_switched_off()"
    if stored_file.view_logging_mod is not None:
        return stored_file.view_logging_mod not in config.get_view_logging_mods()
    if QuizMod.is_page_of_open_attempt(stored_file) and not config.should_download_open_quiz_attempts_of(course_id):
        return True
    return any(mod.is_switched_off(config, stored_file) for mod in ALL_MODS)


def get_mod_plurals():
    result = {}
    for mod in ALL_MODS:
        result[mod.MOD_NAME] = mod.MOD_PLURAL_NAME
    return result
