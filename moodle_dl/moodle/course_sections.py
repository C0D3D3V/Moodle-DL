"""
Checks the sections of a course once for everything that reads them. An error in them is told apart by what it hides:
without a section, an activity or a name, nothing tells where the files are, so the whole answer is refused. Anything
else is left out alone: one odd text should not cost the course. So this is less strict than answer_fields.py.
"""

import re

from moodle_dl.sqlite_transaction import fits_into_database

_ID_AS_TEXT = re.compile(r'[0-9]{1,18}')


class DamagedAnswerError(RuntimeError):
    "Moodle did not answer with what was asked for."


def read_sections(answer: object) -> list[dict]:
    """
    @param answer: Of core_course_get_contents
    @return: The sections. `is_damaged` tells that a text or a file is left out, because it has a wrong type.
    @raise DamagedAnswerError: The answer does not tell where everything is
    """
    return [_read_section(entry) for entry in _require_list(answer, 'sections')]


def read_id(value: object) -> int | None:
    "Moodle sends ids as numbers and as texts."
    if isinstance(value, str) and _ID_AS_TEXT.fullmatch(value):
        return int(value)
    return value if type(value) is int and fits_into_database(value) else None


def _read_section(entry: object) -> dict:
    section = _require_id_and_texts(entry, 'name')
    modules = [_read_module(module) for module in _require_list(section.get('modules'), 'activities')]
    is_damaged = _drop_odd_texts(section, 'summary') or any(module['is_damaged'] for module in modules)
    return {**section, 'modules': modules, 'is_damaged': is_damaged}


def _read_module(entry: object) -> dict:
    module = _require_id_and_texts(entry, 'name', 'modname')
    is_damaged = _drop_odd_texts(module, 'url', 'description')
    if 'contents' in module:
        contents = module['contents'] if isinstance(module['contents'], list) else [None]
        module['contents'] = [content for content in contents if _is_usable_content(content)]
        is_damaged = is_damaged or len(module['contents']) < len(contents)
    return {**module, 'is_damaged': is_damaged}


def _require_list(value: object, name: str) -> list:
    if not isinstance(value, list):
        raise DamagedAnswerError(f'Moodle did not answer with a list of {name}.')
    return value


def _require_id_and_texts(entry: object, *names: str) -> dict:
    "@return: A copy. Each Moodle sends these fields, and never as null."
    if not isinstance(entry, dict):
        raise DamagedAnswerError('Moodle sent something else than a section or an activity.')
    entry_id = read_id(entry.get('id'))
    if entry_id is None or not all(isinstance(entry.get(name), str) for name in names):
        raise DamagedAnswerError('Moodle sent a section or an activity without a usable id, name or type.')
    return {**entry, 'id': entry_id}


def _drop_odd_texts(entry: dict, *names: str) -> bool:
    "@return: Whether one of them was more than null"
    odd_texts = [entry.pop(name) for name in names if name in entry and not isinstance(entry[name], str)]
    return any(text is not None for text in odd_texts)


def _is_usable_content(content: object) -> bool:
    if not isinstance(content, dict):
        return False
    texts = {name: content.get(name, '') for name in ('type', 'filename', 'filepath', 'fileurl')}
    # Moodle sends no path for the address of an activity `url`, and no address for the structure of a book.
    if texts['filepath'] is None:
        del texts['filepath']
    if texts['fileurl'] is None and texts['type'] == 'content':
        del texts['fileurl']
    return all(isinstance(text, str) for text in texts.values())
