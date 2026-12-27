import asyncio

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.mods.common import MoodleMod
from moodle_dl.moodle.remembered_answers import RememberedAnswers
from moodle_dl.moodle.request_helper import RequestHelper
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
) -> list[MoodleMod]:
    result = []
    for mod in ALL_MODS:
        result.append(mod(request_helper, moodle_version, user_id, last_timestamps, config, remembered_answers))
    return result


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


def get_incomplete_module_ids(fetched_mods_files: dict[str, dict]) -> set[int]:
    """
    @param fetched_mods_files: The result of fetch_mods_files(), after ResultBuilder used it
    @return: The module ids, as ResultBuilder gives them to files, of the modules with 'is_incomplete' set
    """
    return {
        module_id if module.get('on_main_page') else module.get('id', 0)
        for mod_courses in fetched_mods_files.values()
        for modules in mod_courses.values()
        for module_id, module in modules.items()
        if module.get('is_incomplete')
    }


def get_mod_plurals():
    result = {}
    for mod in ALL_MODS:
        result[mod.MOD_NAME] = mod.MOD_PLURAL_NAME
    return result
