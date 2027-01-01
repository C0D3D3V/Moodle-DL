"""
Moodle 4.5 and later lists a subsection like a normal section, and its place is the activity `subsection` in the section
above it.
"""

import json
import re

# Moodle adds this only for the Moodle app, see core_course_external::get_course_contents() at v4.5.0
_NAME_FOR_THE_APP = re.compile(r'<span class="course-[a-z0-9_]+">(?P<name>.*)</span>', re.DOTALL)
_ID_AS_TEXT = re.compile(r'[0-9]{1,18}')


def clean_section_name(name: object) -> str:
    "@return: The name without the tag that Moodle puts around that of a subsection. Other tags are part of a name."
    if not isinstance(name, str):
        return ''
    tagged = _NAME_FOR_THE_APP.fullmatch(name)
    return tagged['name'] if tagged is not None else name


def find_parent_names(sections: list) -> list[str]:
    """
    @param sections: The answer of core_course_get_contents, with the modules
    @return: For each section the name of the section it lies in, empty for a normal one and if the parent is not listed
    """
    position_of_id: dict[int, int] = {}
    position_of_instance: dict[tuple[str, int], int] = {}
    for position, section in enumerate(sections):
        if not isinstance(section, dict) or not isinstance(section.get('component'), str):
            continue
        section_id, instance_id = _read_id(section.get('id')), _read_id(section.get('itemid'))
        if section_id is not None:
            position_of_id.setdefault(section_id, position)
        if instance_id is not None:
            position_of_instance.setdefault((section['component'], instance_id), position)

    parent_names: dict[int, str] = {}
    for position, section in enumerate(sections):
        for module in _modules_of(section):
            component = f'mod_{module.get("modname")}'
            child = position_of_id.get(_read_section_id(module.get('customdata')))
            if child is None or sections[child]['component'] != component:
                # After a broken restore, customdata can lack the id.
                child = position_of_instance.get((component, _read_id(module.get('instance'))))
            if child is not None and child != position:
                parent_names.setdefault(child, clean_section_name(section.get('name')))
    return [parent_names.get(position, '') for position in range(len(sections))]


def _modules_of(section: object) -> list[dict]:
    modules = section.get('modules') if isinstance(section, dict) else None
    return [module for module in modules if isinstance(module, dict)] if isinstance(modules, list) else []


def _read_section_id(customdata: object) -> int | None:
    if not isinstance(customdata, str):
        return None
    try:
        fields = json.loads(customdata)
    except (ValueError, RecursionError):
        return None
    return _read_id(fields.get('sectionid')) if isinstance(fields, dict) else None


def _read_id(value: object) -> int | None:
    "Moodle sends ids as numbers and as texts."
    if isinstance(value, str) and _ID_AS_TEXT.fullmatch(value):
        return int(value)
    return value if type(value) is int else None
