"""
Moodle 4.5 and later lists a subsection like a normal section, and its place is the activity `subsection` in the section
above it.
"""

import json

from moodle_dl.file_naming import clean_section_name
from moodle_dl.moodle.course_sections import read_id


def find_parent_names(sections: list[dict]) -> list[str]:
    """
    @param sections: Of read_sections(), with the modules
    @return: For each section the name of the section it lies in, empty for a normal one and if the parent is not listed
    """
    position_of_id: dict[int, int] = {}
    position_of_instance: dict[tuple[str, int], int] = {}
    for position, section in enumerate(sections):
        if not isinstance(section.get('component'), str):
            continue
        section_id, instance_id = read_id(section.get('id')), read_id(section.get('itemid'))
        if section_id is not None:
            position_of_id.setdefault(section_id, position)
        if instance_id is not None:
            position_of_instance.setdefault((section['component'], instance_id), position)

    parent_names: dict[int, str] = {}
    for position, section in enumerate(sections):
        for module in section.get('modules', []):
            component = f'mod_{module.get("modname")}'
            child = position_of_id.get(_read_section_id(module.get('customdata')))
            if child is None or sections[child]['component'] != component:
                # After a broken restore, customdata can lack the id.
                child = position_of_instance.get((component, read_id(module.get('instance'))))
            if child is not None and child != position:
                parent_names.setdefault(child, clean_section_name(section.get('name')))
    return [parent_names.get(position, '') for position in range(len(sections))]


def _read_section_id(customdata: object) -> int | None:
    if not isinstance(customdata, str):
        return None
    try:
        fields = json.loads(customdata)
    except (ValueError, RecursionError):
        return None
    return read_id(fields.get('sectionid')) if isinstance(fields, dict) else None
