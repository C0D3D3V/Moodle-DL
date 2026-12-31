"""
Decides which other addresses in the archive are former ones of this Moodle. A folder can also have files of another
Moodle, or of a copy that a university has made for each year, so without evidence the answer is no.
"""

import re
from collections import defaultdict
from collections.abc import Hashable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from itertools import permutations
from typing import Any
from urllib.parse import quote, urlsplit

from moodle_dl.moodle.answer_fields import get_file_size, get_file_time
from moodle_dl.moodle.hosts import name_of
from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE, PluginFile, find_copied_file, parse_pluginfile_url
from moodle_dl.moodle.quiz_list import NAME_OF_NOTE as NOTE_OF_A_COURSE
from moodle_dl.types import Course, File, MoodleURL

NAME_OF_NOTE = 'former addresses'


@dataclass
class _KnownMoodle:
    "What the archive has from one Moodle, whatever the scheme and `www.` in its address are"

    # As the archive has them, without a slash at the end
    addresses: set[str] = field(default_factory=set)
    # Both have these activities, and they can not be two that only got the same id.
    shared_module_ids: set[int] = field(default_factory=set)
    shared_course_ids: set[int] = field(default_factory=set)
    # Moodle counts the ids up. So all activities up to this one are older than any copy of the Moodle.
    last_id_with_shared_file: int = 0
    is_another_moodle: bool = False

    def add(self, noted: '_KnownMoodle') -> None:
        self.addresses |= noted.addresses
        self.shared_module_ids |= noted.shared_module_ids
        self.shared_course_ids |= noted.shared_course_ids
        self.last_id_with_shared_file = max(self.last_id_with_shared_file, noted.last_id_with_shared_file)


@dataclass(frozen=True)
class _ListedModule:
    course_id: int
    modname: str
    name: str
    # None if the Moodle does not tell it
    context_id: str | None


class FormerAddresses:
    def __init__(
        self, moodle_url: MoodleURL, current_addresses: set[str], moodles_by_name: Mapping[Hashable, _KnownMoodle]
    ):
        """
        @param current_addresses: Without a slash at the end. A Moodle can name itself in another way than config.json.
        @param moodles_by_name: Only this Moodle and what it was before
        """
        self._moodle_url = moodle_url
        self._current_addresses = current_addresses
        self._moodles_by_name = moodles_by_name
        self._former_urls = [_parse_site(address) for address in self._addresses]

    @cached_property
    def _addresses(self) -> list[str]:
        found = {address for moodle in self._moodles_by_name.values() for address in moodle.addresses}
        return sorted(found - self._current_addresses)

    def to_note(self) -> dict:
        "@return: What is proven now, because the files that prove it can change later. Empty if there is nothing"
        moodles = [
            {
                'addresses': sorted(moodle.addresses),
                'last_id_with_shared_file': moodle.last_id_with_shared_file,
                'module_ids': sorted(moodle.shared_module_ids),
                'course_ids': sorted(moodle.shared_course_ids),
            }
            for moodle in self._moodles_by_name.values()
            if moodle.addresses and not moodle.addresses & self._current_addresses and moodle.last_id_with_shared_file
        ]
        return {'moodles': moodles} if moodles else {}

    @property
    def has_any(self) -> bool:
        return bool(self._addresses)

    def has_same_answer(self, site_url: str, module_id: int, request: str) -> bool:
        """
        Whether what the Moodle at that address told is about the same activity here.
        @param module_id: As in AnswerStore, so it can be the id of a course
        """
        if request != NOTE_OF_A_COURSE:
            return self._has_same_activity(site_url, module_id)
        moodle = self._find_moodle(site_url)
        return moodle is not None and (self._is_current(site_url) or module_id in moodle.shared_course_ids)

    def _has_same_activity(self, site_url: str, module_id: int) -> bool:
        moodle = self._find_moodle(site_url)
        # A note of a file is JSON, so its id can have any type.
        if moodle is None or not isinstance(module_id, int):
            return False
        return (
            self._is_current(site_url)
            or module_id <= moodle.last_id_with_shared_file
            or module_id in moodle.shared_module_ids
        )

    def current_address_of(self, file: File) -> str:
        "@return: Where this Moodle has a file of the archive now. Its old address if nobody knows that for sure"
        address = file.content_fileurl
        moodle_file = parse_pluginfile_url(address)
        if moodle_file is None or file.has_instance_id:
            return address
        is_same = self._has_same_activity(_site_of(address, moodle_file), file.module_id)
        return self._to_current_file(address) if is_same else address

    def to_current_address(self, address: str) -> str:
        "@return: The same page or file at the address of today. All other addresses stay."
        for former_url in self._former_urls:
            if (moved_address := self._move(address, former_url)) is not None:
                return moved_address
        return address

    def to_current_files(self, answer: Any) -> Any:
        """
        @param answer: What a former address told, see has_same_answer()
        @return: The same with new addresses of the files. Its texts are compared as they are.
        """
        if isinstance(answer, dict):
            return {
                key: self._to_current_file(value) if key == 'fileurl' else self.to_current_files(value)
                for key, value in answer.items()
            }
        return [self.to_current_files(item) for item in answer] if isinstance(answer, list) else answer

    def _to_current_file(self, address: Any) -> Any:
        moodle_file = parse_pluginfile_url(address)
        if moodle_file is None:
            return address
        site = _site_of(address, moodle_file)
        if self._find_moodle(site) is None:
            return address
        return self._move(address, _parse_site(site)) or address

    def _move(self, address: str, former_url: MoodleURL) -> str | None:
        "@return: None if the address does not belong to the former one, or already to that of today"
        path = find_path_on_moodle(address, former_url)
        if path is None or find_path_on_moodle(address, self._moodle_url) is not None:
            return None
        parts = urlsplit(address)
        folder = former_url.path.rstrip('/')
        # As it is encoded, if the folder is written in the usual way
        if parts.path.lower().startswith(f'{folder}/'.lower()):
            path = parts.path[len(folder) :].lstrip('/')
        else:
            path = quote(path)
        query = f'?{parts.query}' if parts.query else ''
        fragment = f'#{parts.fragment}' if parts.fragment else ''
        return f'{self._moodle_url.url_for_links}{path}{query}{fragment}'

    def with_other_addresses(self, text: str) -> Iterator[str]:
        """
        @return: What the text can have been at another time, without the text itself. After a move back, a remembered
            answer has the address of the time between.
        """
        for old, new in self._changes_of_address:
            other_text = _replace_address(text, old, new)
            if other_text != text:
                yield other_text

    @cached_property
    def _changes_of_address(self) -> list[tuple[str, str]]:
        if not self._addresses:
            return []
        changes = {}
        for old, new in permutations(sorted(self._current_addresses.union(self._addresses)), 2):
            old_scheme, _, old_site = old.partition('://')
            new_scheme, _, new_site = new.partition('://')
            if old_scheme != new_scheme:
                changes[old, new] = None
            # The texts of a Moodle can have both schemes.
            if old_site != new_site:
                changes[f'//{old_site}', f'//{new_site}'] = None
        return list(changes)

    def _find_moodle(self, address: str) -> _KnownMoodle | None:
        return self._moodles_by_name.get(_name_of_address(address))

    def _is_current(self, address: str) -> bool:
        return _name_of_address(address) == _name_of_address(self._moodle_url.url_for_links)


def find_former_addresses(
    moodle_url: MoodleURL,
    core_contents: Mapping[int, list[dict]],
    stored_courses: list[Course],
    note_of_site: Mapping[str, dict],
) -> FormerAddresses:
    """
    A Moodle that has moved still lists files with the same id of the activity, the same path, size and time.
    @param core_contents: The sections of each course as Moodle lists them now
    @param stored_courses: The archive
    @param note_of_site: What to_note() returned in earlier runs, by the address of the Moodle in config.json then
    """
    listed_modules, listed_files = _read_contents(core_contents)
    current_addresses = {moodle_url.url_for_links.rstrip('/')}
    current_addresses.update(_site_of(address, file) for address, file, _ in listed_files)
    current_names = {_name_of_address(address) for address in current_addresses}
    keys_of_listed_files = {key for _, _, key in listed_files}

    moodles: dict[Hashable, _KnownMoodle] = defaultdict(_KnownMoodle)
    for name in current_names:
        moodles[name] = _KnownMoodle()
    for name, noted_moodle in _read_notes(note_of_site, _name_of_address(moodle_url.url_for_links)):
        moodles[name].add(noted_moodle)
    entries = [
        (course.id, entry, *_find_origin(entry))
        for course in stored_courses
        if course.id in core_contents
        for entry in course.files
        if not entry.has_instance_id
    ]
    for course_id, entry, address, moodle_file in entries:
        if moodle_file is None:
            continue
        moodle = moodles[_name_of_address(address)]
        moodle.addresses.add(address)
        module = listed_modules.get(entry.module_id)
        is_from_text = entry.content_type == EMBEDDED_FILE_TYPE
        if module is not None and not is_from_text and not _can_be_same_module(module, course_id, entry, moodle_file):
            moodle.is_another_moodle = True
        if _key_of_file(course_id, entry.module_id, moodle_file, entry) in keys_of_listed_files:
            moodle.last_id_with_shared_file = max(moodle.last_id_with_shared_file, entry.module_id)

    moodles = {
        name: moodle
        for name, moodle in moodles.items()
        if name is not None
        and (name in current_names or (moodle.last_id_with_shared_file > 0 and not moodle.is_another_moodle))
    }
    _find_shared_activities(moodles, listed_modules, entries)
    return FormerAddresses(moodle_url, current_addresses, moodles)


def _read_notes(note_of_site: Mapping[str, dict], name: Hashable) -> Iterator[tuple[Hashable, _KnownMoodle]]:
    """
    @param name: Of this Moodle
    @return: Its former names from its own notes, and the names of those that noted this one as a former one: a Moodle
        can move back.
    """
    for site_url, note in note_of_site.items():
        for noted in _objects(note.get('moodles')):
            addresses = {address for address in _values(noted, 'addresses') if isinstance(address, str)}
            last_id = noted.get('last_id_with_shared_file')
            moodle = _KnownMoodle(
                addresses,
                {id_ for id_ in _values(noted, 'module_ids') if isinstance(id_, int)},
                {id_ for id_ in _values(noted, 'course_ids') if isinstance(id_, int)},
                last_id if isinstance(last_id, int) else 0,
            )
            former_names = {_name_of_address(address) for address in addresses}
            if _name_of_address(site_url) == name:
                for former_name in former_names:
                    yield former_name, moodle
            elif name in former_names:
                moodle.addresses = {_without_password(site_url)}
                yield _name_of_address(site_url), moodle


def _read_contents(
    core_contents: Mapping[int, list[dict]],
) -> tuple[dict[int, _ListedModule], list[tuple[str, PluginFile, tuple]]]:
    "@return: The activities by their id, and the address, the file and the key of each file"
    modules, files = {}, []
    for course_id, sections in core_contents.items():
        for module in (module for section in _objects(sections) for module in _objects(section.get('modules'))):
            module_id, modname = module.get('id'), str(module.get('modname'))
            if not isinstance(module_id, int) or module_id <= 0:
                continue
            context_id = module.get('contextid')
            modules[module_id] = _ListedModule(
                course_id, modname, str(module.get('name')), str(context_id) if context_id else None
            )
            if modname == 'url':
                # It can lead to a file of another Moodle.
                continue
            for content in _objects(module.get('contents')):
                address = content.get('fileurl')
                moodle_file = parse_pluginfile_url(address)
                if moodle_file is not None and content.get('type') == 'file' and not content.get('isexternalfile'):
                    key = _key_of_values(
                        course_id, module_id, moodle_file, get_file_size(content), get_file_time(content)
                    )
                    files.append((address, moodle_file, key))
    return modules, [file for file in files if file[2] is not None]


def _find_shared_activities(
    moodles: Mapping[Hashable, _KnownMoodle],
    listed_modules: Mapping[int, _ListedModule],
    entries: list[tuple[int, File, str | None, PluginFile | None]],
) -> None:
    for course_id, entry, address, _ in entries:
        module = listed_modules.get(entry.module_id)
        if module is None or (module.course_id, module.modname, module.name) != (
            course_id,
            _modname_of(entry),
            str(entry.module_name),
        ):
            continue
        # A text does not tell where it comes from.
        origins = moodles.values() if address is None else [moodles.get(_name_of_address(address))]
        for moodle in origins:
            if moodle is not None:
                moodle.shared_module_ids.add(entry.module_id)
                moodle.shared_course_ids.add(course_id)


def _can_be_same_module(module: _ListedModule, course_id: int, entry: File, moodle_file: PluginFile) -> bool:
    "In one Moodle, an id of an activity never gets another type, another course or another context."
    if (module.course_id, module.modname) != (course_id, _modname_of(entry)):
        return False
    context_id, component = moodle_file.path.split('/')[:2]
    # Files of submissions have the name of a plugin there.
    is_own_file = component == f'mod_{module.modname}'
    return not is_own_file or module.context_id in (None, context_id)


def _find_origin(entry: File) -> tuple[str | None, PluginFile | None]:
    "@return: The address of the Moodle and the file there, None if the entry is no file of a Moodle"
    moodle_file = find_copied_file(entry)
    return (None, None) if moodle_file is None else (_site_of(entry.content_fileurl, moodle_file), moodle_file)


def _site_of(address: str, moodle_file: PluginFile) -> str:
    return f'{urlsplit(address).scheme}://{moodle_file.site}'.rstrip('/')


def _key_of_file(course_id: int, module_id: int, moodle_file: PluginFile, entry: File) -> tuple | None:
    return _key_of_values(course_id, module_id, moodle_file, entry.content_filesize, entry.content_timemodified)


def _key_of_values(course_id: int, module_id: int, moodle_file: PluginFile, size: int, time: int) -> tuple | None:
    is_certain = all(isinstance(value, int) and value > 0 for value in (module_id, size, time))
    return (course_id, module_id, moodle_file.path, size, time) if is_certain else None


def _modname_of(entry: File) -> str:
    "Without the prefix of links and embedded files"
    return entry.module_modname.rpartition('-')[2]


def _parse_site(address: str) -> MoodleURL:
    scheme, _, site = address.partition('://')
    domain, _, path = site.partition('/')
    return MoodleURL(scheme.lower() == 'http', domain, f'/{path}/' if path.strip('/') else '/')


def _name_of_address(address: str) -> Hashable | None:
    try:
        return name_of(_parse_site(address.rstrip('/')))
    except ValueError:
        return None


def _replace_address(text: str, old: str, new: str) -> str:
    "@param old: Of a site, without a slash at the end. Also found where it is a part of another address"
    for old_form, new_form in ((old, new), (quote(old, safe=''), quote(new, safe=''))):
        # Not the beginning of a longer host or folder
        pattern = re.escape(old_form) + r'(?![\w-]|[.:]\w)'
        text = re.sub(pattern, new_form.replace('\\', r'\\'), text, flags=re.IGNORECASE)
    return text


def _without_password(site_url: str) -> str:
    return _parse_site(site_url.rstrip('/')).url_for_links.rstrip('/')


def _values(note: dict, key: str) -> list:
    values = note.get(key)
    return values if isinstance(values, list) else []


def _objects(value: Any) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []
