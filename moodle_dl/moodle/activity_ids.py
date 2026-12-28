"""
Moodle gives each activity two ids: the instance id counts the activities of one type, the course module id all of them.
Archives can have entries with the instance id. This module replaces it, before the comparison looks for the entries.
"""

from collections.abc import Iterator, Mapping
from typing import NamedTuple

from moodle_dl.database import Activity, StateRecorder
from moodle_dl.types import Course

# Indexed by mod name, then by course id, then by course module id, see fetch_mods_files()
FetchedMods = Mapping[str, Mapping[int, Mapping[int, dict]]]


class _ListedActivity(NamedTuple):
    course_id: int
    mod_name: str
    instance_id: int
    module_id: int
    is_on_course_page: bool


def replace_instance_ids(courses: list[Course], fetched_mods: FetchedMods, database: StateRecorder) -> None:
    "Entries of activities that Moodle does not list now keep the instance id, until it lists them again."
    module_ids: dict[Activity, int | None] = {}
    for activity in _iterate_activities(courses, fetched_mods):
        key = Activity(activity.course_id, activity.mod_name, activity.instance_id)
        # An instance id that Moodle names twice belongs to none for certain.
        module_ids[key] = None if key in module_ids else activity.module_id
    database.replace_instance_ids({key: value for key, value in module_ids.items() if value is not None})


def add_ids_of_old_skip_entries(changes: list[Course], fetched_mods: FetchedMods) -> None:
    "An entry in always_skip_files can have the instance id of an activity that is not on the course page."
    activities = list(_iterate_activities(changes, fetched_mods))
    module_ids = {(activity.course_id, activity.mod_name, activity.module_id) for activity in activities}
    instance_id_of = {
        (activity.course_id, activity.mod_name, activity.module_id): activity.instance_id
        for activity in activities
        if not activity.is_on_course_page
        # Then the entry can be meant for the other activity.
        and (activity.course_id, activity.mod_name, activity.instance_id) not in module_ids
    }
    for course in changes:
        for file in course.files:
            file.instance_id = instance_id_of.get((course.id, file.mod_name, file.module_id))


def _iterate_activities(courses: list[Course], fetched_mods: FetchedMods) -> Iterator[_ListedActivity]:
    for mod_name, modules_of_courses in fetched_mods.items():
        for course in courses:
            for module_id, module in modules_of_courses.get(course.id, {}).items():
                instance_id = module.get('id')
                if _is_id(instance_id) and _is_id(module_id):
                    yield _ListedActivity(course.id, mod_name, instance_id, module_id, 'on_main_page' in module)


def _is_id(value: object) -> bool:
    return isinstance(value, int) and 0 < value < 2**63
