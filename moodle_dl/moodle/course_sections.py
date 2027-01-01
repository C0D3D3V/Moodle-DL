"""
Reads the sections of a course once, so that everything that goes through them finds only the promised types. A part
that can not be read costs only itself.
"""

import re

from moodle_dl.sqlite_transaction import fits_into_database

_TYPES_IN_SECTION = {'name': str, 'summary': str, 'modules': list}
_TYPES_IN_MODULE = {'name': str, 'url': str, 'description': str, 'contents': list}
_ID_AS_TEXT = re.compile(r'[0-9]{1,18}')


def read_sections(answer: list) -> list[dict]:
    """
    @param answer: Of core_course_get_contents
    @return: One section for each entry, in the same order. Fields of a wrong type are left out, and `is_damaged` tells
        that something is missing because of it. An entry that is no section has only this field.
    """
    return [_read_section(entry) for entry in answer]


def read_id(value: object) -> int | None:
    "Moodle sends ids as numbers and as texts."
    if isinstance(value, str) and _ID_AS_TEXT.fullmatch(value):
        return int(value)
    return value if type(value) is int and fits_into_database(value) else None


def _read_section(entry: object) -> dict:
    if not isinstance(entry, dict):
        return {'is_damaged': True}
    section, is_damaged = _select_fields(entry, _TYPES_IN_SECTION)
    if 'id' in section:
        section['id'] = read_id(section['id'])
        if section['id'] is None:
            del section['id']
            is_damaged = True
    if 'modules' in section:
        modules = [_read_module(module) for module in section['modules']]
        section['modules'] = [module for module, _ in modules if module is not None]
        is_damaged = is_damaged or any(is_module_damaged for _, is_module_damaged in modules)
    return {**section, 'is_damaged': is_damaged}


def _read_module(entry: object) -> tuple[dict | None, bool]:
    "@return: The activity, None if nothing tells which one it is, and whether something is missing"
    if not isinstance(entry, dict) or not isinstance(entry.get('modname', ''), str):
        return None, True
    module, is_damaged = _select_fields(entry, _TYPES_IN_MODULE)
    if 'id' in module:
        module['id'] = read_id(module['id'])
        if module['id'] is None:
            return None, True
    if 'contents' in module:
        contents = [content for content in module['contents'] if isinstance(content, dict)]
        is_damaged = is_damaged or len(contents) < len(module['contents'])
        module['contents'] = contents
    return module, is_damaged


def _select_fields(entry: dict, types: dict[str, type]) -> tuple[dict, bool]:
    "@return: The entry without the fields of a wrong type, and whether one of them was more than a text that is null"
    wrong = {name for name, expected in types.items() if name in entry and not isinstance(entry[name], expected)}
    is_damaged = any(entry[name] is not None or types[name] is not str for name in wrong)
    return {name: value for name, value in entry.items() if name not in wrong}, is_damaged
