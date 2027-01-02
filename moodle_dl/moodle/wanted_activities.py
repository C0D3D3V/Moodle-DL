"""
Decides which activities the user wants, before Moodle is asked for their details. Some of these requests log a view.
What the archive has of an activity that is left out stays as it is.
"""

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.moodle_constants import course_events_module_id
from moodle_dl.types import SECTION_ID_OF_EVENTS, SECTION_ID_OFF_COURSE_PAGE, File, UnreadPart, is_section_excluded


class WantedActivities:
    def __init__(self, config: ConfigHelper, core_contents: dict[int, list[dict]]):
        "@param core_contents: The sections of each course, of read_sections()"
        self._pages = {
            course_id: _CoursePage(sections, config.get_excluded_sections(course_id))
            for course_id, sections in core_contents.items()
        }

    def is_wanted(self, course_id: int, module_id: int) -> bool:
        "@param module_id: The course module id, also of an activity that the course page does not show"
        return self._page_of(course_id).find_wanted_section(module_id) is not None

    def are_wanted_off_course_page(self, course_id: int) -> bool:
        "Whether the user wants the activities that the course page does not show"
        return not self._page_of(course_id).is_excluded(SECTION_ID_OFF_COURSE_PAGE)

    def find_wanted_section(self, course_id: int, file: File) -> int | None:
        "@return: The section that the activity of the file has now, None if the user does not want it"
        page = self._page_of(course_id)
        return page.find_wanted_section(page.find_module_id(file))

    def find_part_left_out(self, course_id: int, fetched_mods_files: dict[str, dict]) -> UnreadPart:
        """
        @param fetched_mods_files: Of fetch_mods_files(). It names also activities that the course page does not show.
        @return: All stored files of the activities that are left out, also if they were in another section
        """
        page = self._page_of(course_id)
        existing_ids = {*page.sections_of_modules}
        for courses in fetched_mods_files.values():
            existing_ids.update(courses.get(course_id, {}))

        def is_left_out(file: File) -> bool:
            module_id = page.find_module_id(file)
            if page.find_wanted_section(module_id) is not None:
                return False
            # A quiz can be missing because its course was not asked, see QuizMod.
            is_quiz = file.module_modname.rpartition('-')[2] == 'quiz'
            return module_id in existing_ids or file.has_instance_id or is_quiz

        return UnreadPart('', None, is_left_out, is_left_out_by_user=True)

    def _page_of(self, course_id: int) -> '_CoursePage':
        # A list of Moodle can name a course that nobody asked for.
        return self._pages.get(course_id) or _CoursePage([], [])


class _CoursePage:
    def __init__(self, sections: list[dict], excluded_section_ids: list[int]):
        self._excluded_section_ids = excluded_section_ids
        # By course module id. A damaged page can show an activity twice.
        self.sections_of_modules: dict[int, list[int]] = {course_events_module_id: [SECTION_ID_OF_EVENTS]}
        self._module_ids_of_instances: dict[tuple[str, str], int] = {}
        for section in sections:
            for module in section['modules']:
                self.sections_of_modules.setdefault(module['id'], []).append(section['id'])
                self._module_ids_of_instances[module['modname'], str(module.get('instance'))] = module['id']

    def is_excluded(self, section_id: int) -> bool:
        return is_section_excluded(section_id, self._excluded_section_ids)

    def find_wanted_section(self, module_id: int | None) -> int | None:
        section_ids = self.sections_of_modules.get(module_id, [SECTION_ID_OFF_COURSE_PAGE])
        return next((section_id for section_id in section_ids if not self.is_excluded(section_id)), None)

    def find_module_id(self, file: File) -> int | None:
        "@return: The course module id, None if the entry has an instance id that the course page does not show"
        if not file.has_instance_id:
            return file.module_id
        modname = file.module_modname.rpartition('-')[2]
        return self._module_ids_of_instances.get((modname, str(file.module_id)))
