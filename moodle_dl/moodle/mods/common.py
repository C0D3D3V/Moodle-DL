import logging
import math
from abc import ABCMeta, abstractmethod
from collections.abc import Callable

from moodle_dl.config import ConfigHelper
from moodle_dl.file_naming import FileNaming
from moodle_dl.http_connections import gather_or_cancel
from moodle_dl.moodle.error_answers import CODES_OF_HIDDEN_CONTENT
from moodle_dl.moodle.former_addresses import FormerAddresses
from moodle_dl.moodle.offline_page import PageSite
from moodle_dl.moodle.remembered_answers import RememberedAnswers
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError
from moodle_dl.moodle.saved_posts import SavedPosts
from moodle_dl.moodle.wanted_activities import WantedActivities
from moodle_dl.types import Course, File
from moodle_dl.utils import PathTools as PT
from moodle_dl.utils import get_nested, run_with_final_message


def path_starts_with(beginning: str, file: File) -> bool:
    # On Windows, the path was stored with backslashes.
    return file.content_filepath.replace('\\', '/').startswith(beginning)


class MoodleMod(metaclass=ABCMeta):
    """
    Common class for a Moodle module endpoint
    """

    MOD_NAME = None
    MOD_PLURAL_NAME = None
    MOD_MIN_VERSION = None
    # Whether a Moodle can lack it, because it is a type of activity
    IS_ACTIVITY_TYPE = True
    # Whether also a course without a wanted activity is asked for its list
    NEEDS_LISTS_OF_ALL_COURSES = False

    # What a sync normally reads only after a change, and a full sync always
    READ_AFTER_CHANGE: str | None = None
    # What also a full sync reads only after a change, because reading it again can log a view
    LOGS_VIEW_IF_READ_AGAIN: str | None = None

    def __init__(
        self,
        request_helper: RequestHelper,
        moodle_version: int,
        user_id: int,
        last_timestamps: dict[str, dict[int, int]],
        config: ConfigHelper,
        remembered_answers: RememberedAnswers,
        saved_posts: SavedPosts,
        naming: FileNaming,
        former_addresses: FormerAddresses,
        is_full_sync: bool = False,
    ):
        """
        @param last_timestamps: A Dict per mod of timestamps per course module id,
                                prevents downloading older content of a corse module
        @param is_full_sync: Read everything, also what a sync skips without a change
        @param remembered_answers: For functions that log a view, so that they are only called after a change
        @param saved_posts: The posts of all forums in the archive
        """

        self.client = request_helper
        self.version = moodle_version
        self.user_id = user_id
        self.last_timestamps = last_timestamps
        self.config = config
        self.remembered_answers = remembered_answers
        self.saved_posts = saved_posts
        self.naming = naming
        self.page_site = PageSite(request_helper.moodle_url, former_addresses)
        self.is_full_sync = is_full_sync

    def is_switched_on(self) -> bool:
        "Whether the user and the version of Moodle allow what READ_AFTER_CHANGE or LOGS_VIEW_IF_READ_AGAIN names"
        return True

    def get_last_timestamp(self, module_id: int) -> int:
        "@return: The time of the newest saved content of the module (Unix seconds), 0 if there is none"
        return self.last_timestamps.get(self.MOD_NAME, {}).get(module_id, 0)

    @classmethod
    @abstractmethod
    def download_condition(cls, config: ConfigHelper, file: File) -> bool:
        """
        Return True if moodle-dl is configured to downloaded the given file
        This condition is applied after comparing the current status with the local database
        """
        # TODO: Make module download conditions more granular and more generally
        # (do not only filter "deleted" mod files but all?)

    @classmethod
    def is_switched_off(cls, config: ConfigHelper, stored_file: File) -> bool:
        """
        Whether a sync no longer lists this file of the archive, because the option for this part of the activity is
        off. A link or a picture whose text is not known counts as listed.
        """
        return not cls.download_condition(config, stored_file)

    @classmethod
    def _is_from_this_activity(cls, stored_file: File) -> bool:
        "Also a link or a picture in a text of the activity, whose modname has a prefix"
        return f'-{stored_file.module_modname}'.endswith(f'-{cls.MOD_NAME}')

    async def fetch_mod_entries(
        self, courses: list[Course], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:
        if self.version < self.MOD_MIN_VERSION:
            return {}
        if self._is_missing_on_the_site(core_contents):
            logging.debug('The Moodle has no %s', self.MOD_PLURAL_NAME)
            return {}

        if self.IS_ACTIVITY_TYPE and not self.NEEDS_LISTS_OF_ALL_COURSES:
            wanted_activities = WantedActivities(self.config, core_contents)
            courses = [course for course in courses if wanted_activities.can_have_wanted(course.id, self.MOD_NAME)]
            if not courses:
                # For an empty list, Moodle answers with the activities of every course of the user.
                return {}

        result = await self.real_fetch_mod_entries(courses, core_contents)
        logging.info('Loaded all %s', self.MOD_PLURAL_NAME)
        return result

    def _is_missing_on_the_site(self, core_contents: dict[int, list[dict]]) -> bool:
        if not self.IS_ACTIVITY_TYPE or not self.client.lacks_activity_type(self.MOD_NAME):
            return False
        # If a course has such an activity, its functions are only closed. Then its saved files are not deleted.
        return not any(self.find_modules(sections) for sections in core_contents.values())

    @classmethod
    def find_modules(cls, sections: list[dict]) -> list[dict]:
        "@return: The activities of this type on the page of a course"
        return [module for module in cls._get_modules(sections) if module.get('modname') == cls.MOD_NAME]

    @staticmethod
    def _get_modules(sections: list[dict]) -> list[dict]:
        lists_of_modules = [section.get('modules') for section in sections]
        return [
            module
            for modules in lists_of_modules
            if isinstance(modules, list)
            for module in modules
            if isinstance(module, dict)
        ]

    def select_wanted(
        self, modules_of_courses: dict[int, dict[int, dict]], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:
        """
        Ask Moodle for details only of these activities.
        @param modules_of_courses: Indexed by course id, then course module id
        """
        wanted_activities = WantedActivities(self.config, core_contents)
        return {
            course_id: {id_: module for id_, module in modules.items() if wanted_activities.is_wanted(course_id, id_)}
            for course_id, modules in modules_of_courses.items()
        }

    def get_indexed_ids_of_mod_instances(self, mod_instances: dict[int, dict[int, dict]]):
        """
        @param mod_instances: Dictionary of all mod instanced, indexed by courses, then module id
        """
        mod_instances_ids = {}
        idx = 0
        for _, modules in mod_instances.items():
            for _, mod in modules.items():
                mod_instances_ids[str(idx)] = mod['id']
                idx += 1
        return mod_instances_ids

    def get_data_for_mod_entries_endpoint(self, courses: list[Course]):
        # Create a dictionary with all the courses we want to request
        course_ids = {}
        for idx, course in enumerate(courses):
            course_ids[str(idx)] = course.id
        return {'courseids': course_ids}

    @abstractmethod
    async def real_fetch_mod_entries(
        self, courses: list[Course], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:
        """
        Fetches the mod entries for all courses
        @return: Dictionary of all course modules of that mod type, indexed by course id, then course module id.
            If something of a module could not be read, call add_unread_part() or add_refused_part() for it.
        """

    @staticmethod
    def add_unread_part(
        module: dict, contains: Callable[[File], bool], only_if_stored: Callable[[File], bool] | None = None
    ):
        """
        The stored files of the module for which contains() is true do not count as deleted if they are missing in the
        result. Name only what the refused call would have listed, because Moodle can refuse it for good.
        @param only_if_stored: Only if the archive has a file of the module for which this is true
        """
        module.setdefault('unread_parts', []).append((contains, only_if_stored))

    @classmethod
    def add_refused_part(cls, module: dict, error: RequestRejectedError, contains: Callable[[File], bool]):
        """
        Like add_unread_part(), but the files count as deleted if Moodle hides exactly this content from the student.
        Every other refusal, also an unknown one, says nothing about the content.
        """
        logging.debug('Moodle refused a part of the %s %r: %s', cls.MOD_NAME, module.get('name', ''), error)
        if error.error_code not in CODES_OF_HIDDEN_CONTENT:
            cls.add_unread_part(module, contains)

    @staticmethod
    def set_props_of_file(file_dict: dict, **props):
        for prop, value in props.items():
            if (
                file_dict.get(prop) is not None
                and file_dict[prop] != ''
                and file_dict[prop] != value
                and (prop != 'filepath' or file_dict[prop] != '/')
            ):
                logging.debug('Overwriting %r with %r of file %s', prop, value, file_dict)
            file_dict[prop] = value

    @classmethod
    def set_props_of_files(cls, files: list[dict], **props):
        for file_dict in files:
            cls.set_props_of_file(file_dict, **props)

    @staticmethod
    def set_base_file_path_of_file(file_dict: dict, base_file_path: str):
        old_file_path = file_dict.get('filepath')
        if old_file_path is not None and old_file_path != '/':
            file_dict['filepath'] = PT.make_path(base_file_path, old_file_path.strip('/'))
        else:
            file_dict['filepath'] = base_file_path

    @classmethod
    def set_base_file_path_of_files(cls, files: list[dict], base_file_path: str):
        for file_dict in files:
            cls.set_base_file_path_of_file(file_dict, base_file_path)

    @classmethod
    async def run_async_load_function_on_mod_entries(cls, entries: dict[int, dict[int, dict]], load_function):
        """
        Runs a load function on every module in a given entries list
        @param entries: Dictionary of all module entries, indexed by courses, then module id
        """
        ctr = 0
        total_entries = 0
        for _, entries_in_course in entries.items():
            total_entries += len(entries_in_course)

        if total_entries == 0:
            return
        ctr_digits = int(math.log10(total_entries)) + 1

        async_features = []
        for course_id, entries_in_course in entries.items():
            for module_id, entry in entries_in_course.items():
                ctr += 1

                # Example: [ 5/16] Loaded assign 123 in course 456 "Assignment name"
                loaded_message = (
                    f'[%(ctr){ctr_digits}d/%(total){ctr_digits}d] Loaded %(mod_name)s %(module_id)d'
                    + ' in course %(course_id)d "%(module_name)s"'
                )

                async_features.append(
                    run_with_final_message(
                        load_function,
                        entry,
                        loaded_message,
                        {
                            'ctr': ctr,
                            'total': total_entries,
                            'mod_name': cls.MOD_NAME,
                            'module_id': module_id,
                            'course_id': course_id,
                            'module_name': entry.get('name', ''),
                        },
                    )
                )

        await gather_or_cancel(*async_features)

    @classmethod
    async def run_async_collect_function_on_list(
        cls,
        entries: list[dict],
        collect_function,
        collect_kind: str,
        format_mapping: dict,
    ) -> list[dict]:
        "Runs a collect function on every entry in a given entries list"
        total_entries = len(entries)
        if total_entries == 0:
            return []
        ctr_digits = int(math.log10(total_entries)) + 1

        async_features = []
        for ctr, entry in enumerate(entries):
            # Example: [ 5/16] Loaded forum discussion 123 "Good discussion"
            loaded_message = (
                f'[%(ctr){ctr_digits}d/%(total){ctr_digits}d] Loaded %(mod_name)s %(collect_kind)s'
                + ' %(collect_id)d "%(collect_name)s"'
            )

            async_features.append(
                run_with_final_message(
                    collect_function,
                    entry,
                    loaded_message,
                    {
                        'ctr': ctr + 1,
                        'total': total_entries,
                        'mod_name': cls.MOD_NAME,
                        'collect_kind': collect_kind,
                        'collect_id': get_nested(entry, format_mapping['collect_id'], 0),
                        'collect_name': get_nested(entry, format_mapping['collect_name'], ''),
                    },
                )
            )

        result = []
        for feature_result in await gather_or_cancel(*async_features):
            if isinstance(feature_result, list):
                result.extend(feature_result)
            elif feature_result is not None:
                result.append(feature_result)
        return result

    @classmethod
    def get_module_in_core_contents(cls, course_id: int, module_id: int, core_contents: dict[int, list[dict]]) -> dict:
        modules = cls._get_modules(core_contents.get(course_id, []))
        return next((module for module in modules if module.get('id', 0) == module_id), {})

    @staticmethod
    def add_module(result: dict, course_id: int, module_id: int, module: dict):
        if course_id not in result:
            result[course_id] = {}
        if module_id in result[course_id]:
            logging.warning('Got duplicated module %s in course %s', module_id, course_id)
        result[course_id][module_id] = module
