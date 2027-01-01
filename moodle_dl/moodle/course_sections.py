"""
Checks the sections of a course once for everything that reads them. An error in them is told apart by what it hides:
without a section, an activity or a name, nothing tells where the files are, so the whole answer is refused. Anything
else is left out alone: one odd text should not cost the course. So this is less strict than answer_fields.py.
"""

import re

from moodle_dl.moodle.answer_fields import DamagedAnswerError
from moodle_dl.sqlite_transaction import fits_into_database
from moodle_dl.types import VIEW_LOGGING_MODS

_ID_AS_TEXT = re.compile(r'[0-9]{1,18}')


def read_sections(answer: object) -> list[dict]:
    """
    @param answer: Of core_course_get_contents
    @return: The sections. `is_damaged` tells that a text or a file is left out, because it has a wrong type.
        A file with an odd address or type stays.
    @raise DamagedAnswerError: The answer does not tell where everything is
    """
    return [_read_section(entry) for entry in _require_list(answer, 'sections')]


def read_id(value: object) -> int | None:
    "Moodle sends ids as numbers and as texts."
    if isinstance(value, str) and _ID_AS_TEXT.fullmatch(value):
        return int(value)
    return value if type(value) is int and fits_into_database(value) else None


def _read_section(entry: object) -> dict:
    section = _require_id_and_texts(entry, 'a section', 'name')
    place = f'section {section["id"]}'
    modules = [
        _read_module(module, place) for module in _require_list(section.get('modules'), f'activities of {place}')
    ]
    is_damaged = _drop_odd_texts(section, 'summary') or any(module['is_damaged'] for module in modules)
    return {**section, 'modules': modules, 'is_damaged': is_damaged}


def _read_module(entry: object, place: str) -> dict:
    module = _require_id_and_texts(entry, f'an activity of {place}', 'name', 'modname')
    is_damaged = _drop_odd_texts(module, 'url', 'description')
    # Their only file is the one at this address.
    is_damaged = is_damaged or (module['modname'] in VIEW_LOGGING_MODS and not module.get('url'))
    if 'contents' in module:
        contents = module['contents'] if isinstance(module['contents'], list) else [None]
        module['contents'] = [content for content in contents if _is_usable_content(content)]
        is_damaged = is_damaged or len(module['contents']) < len(contents)
    return {**module, 'is_damaged': is_damaged}


def _require_list(value: object, name: str) -> list:
    if not isinstance(value, list):
        raise DamagedAnswerError(f'Moodle did not answer with a list of {name}.')
    return value


def _require_id_and_texts(entry: object, kind: str, *names: str) -> dict:
    """
    @param kind: For the error, which names no text of Moodle
    @return: A copy. Each Moodle sends these fields, and never as null.
    """
    if not isinstance(entry, dict):
        raise DamagedAnswerError(f'Moodle sent something else than an object for {kind}.')
    entry_id = read_id(entry.get('id'))
    if entry_id is None:
        raise DamagedAnswerError(f'Moodle sent {kind} without a usable id.')
    for name in names:
        if not isinstance(entry.get(name), str):
            raise DamagedAnswerError(f'Moodle sent {kind} without a usable {name}. Its id is {entry_id}.')
    return {**entry, 'id': entry_id}


def _drop_odd_texts(entry: dict, *names: str) -> bool:
    "@return: Whether one of them was more than null"
    odd_texts = [entry.pop(name) for name in names if name in entry and not isinstance(entry[name], str)]
    return any(text is not None for text in odd_texts)


def _is_usable_content(content: object) -> bool:
    "An odd address or type goes through, so that the file counts as failed. An odd name or folder would end the run."
    if not isinstance(content, dict):
        return False
    # Moodle sends no folder for the address of an activity `url`.
    folder = content.get('filepath')
    return isinstance(content.get('filename', ''), str) and (folder is None or isinstance(folder, str))
