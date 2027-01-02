"""
Decides which activities the user wants, before Moodle is asked for their details. Some of these requests log a view.
What the archive has of an activity that is left out stays as it is.
"""

from collections.abc import Callable

from moodle_dl.config import ConfigHelper
from moodle_dl.types import SECTION_ID_OFF_COURSE_PAGE, File, UnreadPart, is_section_excluded


class WantedActivities:
    def __init__(self, config: ConfigHelper, core_contents: dict[int, list[dict]]):
        "@param core_contents: The sections of each course, of read_sections()"
        self._excluded_sections = {course_id: config.get_excluded_sections(course_id) for course_id in core_contents}
        self._modules_and_sections: dict[int, dict[int, tuple[dict, list[int]]]] = {
            course_id: _find_sections_of_modules(sections) for course_id, sections in core_contents.items()
        }

    def is_wanted(self, course_id: int, module_id: int) -> bool:
        "@param module_id: The course module id, also of an activity that the course page does not show"
        _, section_ids = self._modules_and_sections.get(course_id, {}).get(
            module_id, ({}, [SECTION_ID_OFF_COURSE_PAGE])
        )
        return any(self._is_section_wanted(course_id, section_id) for section_id in section_ids)

    def can_have_wanted(self, course_id: int, modname: str) -> bool:
        "Whether the course can have a wanted activity of this type. The course page does not show all of them."
        return self._is_section_wanted(course_id, SECTION_ID_OFF_COURSE_PAGE) or any(
            module.get('modname') == modname and self.is_wanted(course_id, module_id)
            for module_id, (module, _) in self._modules_and_sections.get(course_id, {}).items()
        )

    def find_parts_left_out(self, course_id: int) -> list[UnreadPart]:
        "@return: They cover all stored files of the activities that are left out, also if they were in another section"
        parts = [
            part
            for module_id, (module, _) in self._modules_and_sections.get(course_id, {}).items()
            if not self.is_wanted(course_id, module_id)
            for part in (
                _leave_out('', _has_key('module', module_id)),
                _leave_out(module.get('modname', ''), _has_key('instance', module.get('instance'))),
            )
        ]
        if not self._is_section_wanted(course_id, SECTION_ID_OFF_COURSE_PAGE):
            parts.append(
                _leave_out('', lambda file: file.section_id == SECTION_ID_OFF_COURSE_PAGE or file.has_instance_id)
            )
        return parts

    def _is_section_wanted(self, course_id: int, section_id: int) -> bool:
        return not is_section_excluded(section_id, self._excluded_sections.get(course_id, []))


def _find_sections_of_modules(sections: list[dict]) -> dict[int, tuple[dict, list[int]]]:
    "@return: By course module id. A damaged page can show an activity twice."
    result: dict[int, tuple[dict, list[int]]] = {}
    for section in sections:
        for module in section.get('modules', []):
            result.setdefault(module.get('id', 0), (module, []))[1].append(section.get('id', 0))
    return result


def _leave_out(modname: str, contains: Callable[[File], bool]) -> UnreadPart:
    return UnreadPart(modname, None, contains, is_left_out_by_user=True)


def _has_key(kind: str, activity_id: int | None) -> Callable[[File], bool]:
    "See File.activity_key"
    return lambda file: file.activity_key == (kind, activity_id)
