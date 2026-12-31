"""
Decides which other addresses in the archive are former ones of this Moodle, and which activities are the same there and
here. A folder can also have files of another Moodle, or of a copy that a university has made for each year, so without
evidence the answer is no.
"""

import re
from collections import defaultdict
from collections.abc import Container, Hashable, Mapping
from dataclasses import dataclass, field, replace
from functools import cached_property, lru_cache
from typing import Any
from urllib.parse import parse_qs, urlsplit

from moodle_dl.moodle.answer_fields import find_objects, get_file_size, get_file_time
from moodle_dl.moodle.hosts import name_of
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE, PluginFile, find_copied_file, parse_pluginfile_url
from moodle_dl.moodle.quiz_list import NAME_OF_NOTE as NOTE_OF_QUIZZES
from moodle_dl.types import Course, File, MoodleURL

NAME_OF_NOTE = 'former addresses'

# Their entries always have the name that the activity had in the last run. Others keep an older one.
_TYPES_WITH_CURRENT_NAME = ('file', 'folder_file', 'book_file')
# The description of a link or of an activity that is only saved as a page
_UNKNOWN_MODNAME = 'url_description'
_ACTIVITY_PAGE = re.compile(r'mod/\w+/view\.php')
_LARGEST_ID = 2**63 - 1


@dataclass
class _SharedIds:
    "Ids that mean the same in two Moodles"

    # Moodle counts ids up. So everything up to this one is older than any copy of the Moodle.
    last_certain: int = 0
    # Later ones with other evidence, because a Moodle and its copy give the same number to different things.
    later: set[int] = field(default_factory=set)

    def __contains__(self, id_: Any) -> bool:
        # What the database has can be of any type.
        return isinstance(id_, int) and (id_ <= self.last_certain or id_ in self.later)

    def __or__(self, other: '_SharedIds') -> '_SharedIds':
        last_certain = max(self.last_certain, other.last_certain)
        return _SharedIds(last_certain, {id_ for id_ in self.later | other.later if id_ > last_certain})

    def __and__(self, other: '_SharedIds') -> '_SharedIds':
        last_certain = min(self.last_certain, other.last_certain)
        later = {id_ for id_ in self.later | other.later if id_ > last_certain and id_ in self and id_ in other}
        return _SharedIds(last_certain, later)


@dataclass(frozen=True)
class _KnownMoodle:
    "What is known about the Moodle at one name, whatever the scheme and `www.` in its address are"

    # As the archive has them, without a slash at the end
    addresses: frozenset[str] = frozenset()
    module_ids: _SharedIds = field(default_factory=_SharedIds)
    context_ids: _SharedIds = field(default_factory=_SharedIds)
    # There are signs that both went on separately. What is older is still the same, but it can have changed there.
    is_copy: bool = False

    def __or__(self, other: '_KnownMoodle') -> '_KnownMoodle':
        return _KnownMoodle(
            self.addresses | other.addresses,
            self.module_ids | other.module_ids,
            self.context_ids | other.context_ids,
            self.is_copy or other.is_copy,
        )

    def seen_through(self, between: '_KnownMoodle') -> '_KnownMoodle':
        "@param between: The Moodle that knows this one. Only what is the same in all three counts."
        return _KnownMoodle(
            self.addresses,
            self.module_ids & between.module_ids,
            self.context_ids & between.context_ids,
            self.is_copy or between.is_copy,
        )


@dataclass(frozen=True)
class _ListedModule:
    course_id: int
    modname: str
    name: str
    # None if the Moodle does not tell it
    context_id: str | None


@dataclass(frozen=True)
class _Entry:
    "An entry of the archive"

    course_id: int
    file: File
    # None if it does not tell where it comes from, like a text
    address: str | None
    moodle_file: PluginFile | None

    @property
    def name_of_moodle(self) -> Hashable | None:
        return None if self.address is None else name_of_address(self.address)

    @property
    def is_from_text(self) -> bool:
        return self.file.content_type == EMBEDDED_FILE_TYPE

    @property
    def modname(self) -> str:
        "Without the prefix of links and embedded files"
        return self.file.module_modname.rpartition('-')[2]


class FormerAddresses:
    def __init__(
        self,
        moodle_url: MoodleURL,
        current_addresses: set[str],
        moodles: Mapping[Hashable, _KnownMoodle],
        listed_modules: Mapping[int, _ListedModule],
        compared_course_ids: set[int],
        is_first_run_here: bool,
    ):
        """
        @param current_addresses: Without a slash at the end. A Moodle can name itself in another way than config.json.
        @param moodles: By their names, only this Moodle and what it was before
        @param compared_course_ids: Where the texts of the archive were compared with those of this Moodle
        @param is_first_run_here: Whether the last run was at another address
        """
        self.moodle_url = moodle_url
        self.current_addresses = current_addresses
        self._is_first_run_here = is_first_run_here
        self._moodles = moodles
        self._listed_modules = listed_modules
        self._compared_course_ids = compared_course_ids

    @cached_property
    def addresses(self) -> list[str]:
        found = {address for moodle in self._moodles.values() for address in moodle.addresses}
        return sorted(found - self.current_addresses)

    @cached_property
    def _modules_of_context(self) -> dict[str, list[int]]:
        modules = defaultdict(list)
        for module_id, module in self._listed_modules.items():
            modules[str(module.context_id)].append(module_id)
        return modules

    @property
    def has_just_moved(self) -> bool:
        "Whether the last run was at a former address"
        return self._is_first_run_here and bool(self.to_note())

    @property
    def is_copy(self) -> bool:
        "Whether a former address belongs to a Moodle that seems to go on there"
        return any(moodle.is_copy for moodle in self._moodles.values())

    def to_note(self) -> dict:
        "@return: What is proven now, because the files that prove it can change later. Empty if there is nothing"
        current_names = {name_of_address(address) for address in self.current_addresses}
        moodles = [
            {
                'addresses': sorted(moodle.addresses),
                'last_module_id': moodle.module_ids.last_certain,
                'later_module_ids': sorted(moodle.module_ids.later),
                'last_context_id': moodle.context_ids.last_certain,
                'later_context_ids': sorted(moodle.context_ids.later),
                'is_copy': moodle.is_copy,
            }
            for name, moodle in self._moodles.items()
            if name not in current_names
        ]
        if not moodles:
            return {}
        moodles.sort(key=lambda moodle: moodle['addresses'])
        return {'moodles': moodles, 'compared_course_ids': sorted(self._compared_course_ids)}

    def is_known(self, address: str) -> bool:
        return name_of_address(address) in self._moodles

    def is_same_activity(self, address: str, module_id: int) -> bool:
        "@param address: Of the Moodle where an activity had this course module id"
        moodle = self._moodles.get(name_of_address(address))
        return moodle is not None and (self._is_current(address) or module_id in moodle.module_ids)

    def can_be_same_target(self, address: str, link: str, path: str) -> bool:
        """
        For a link that the same activity had at a former address and has here
        @param address: Of the Moodle that the link leads to
        @param path: Of the link, below that address
        """
        moodle = self._moodles.get(name_of_address(address))
        if moodle is None:
            return False
        return self._is_current(address) or not moodle.is_copy or self._is_shared_target(moodle, link, path) is True

    def is_same_target(self, address: str, link: str, path: str) -> bool:
        """
        The same for any link. A teacher of a copy can also link something that exists only in the original, so the
        target must be the same activity, or at least one that is listed here.
        """
        if not self.can_be_same_target(address, link, path):
            return False
        moodle = self._moodles[name_of_address(address)]
        return self._is_shared_target(moodle, link, path) is not False or self._is_listed_target(link, path)

    def _is_shared_target(self, moodle: _KnownMoodle, link: str, path: str) -> bool | None:
        "@return: None if the link leads neither to a file nor to an activity"
        if file := parse_pluginfile_url(link):
            context_id = file.path.split('/')[0]
            modules = self._modules_of_context.get(context_id, [])
            return _to_id(context_id) in moodle.context_ids or any(id_ in moodle.module_ids for id_ in modules)
        module_id = _find_module_id(link, path)
        return None if module_id is None else module_id in moodle.module_ids

    def _is_listed_target(self, link: str, path: str) -> bool:
        if file := parse_pluginfile_url(link):
            return file.path.split('/')[0] in self._modules_of_context
        return _find_module_id(link, path) in self._listed_modules

    def has_same_answer(self, site_url: str, module_id: int, request: str) -> bool:
        """
        Whether what the Moodle at that address told is still right here. An answer of a copy can lack a change that was
        made here before the first run here.
        @param module_id: As in AnswerStore, so it can be the id of a course
        """
        if request == NAME_OF_NOTE or not self.is_known(site_url):
            return False
        if self._is_current(site_url):
            return True
        # See has_same_quizzes()
        is_same = request == NOTE_OF_QUIZZES or self.is_same_activity(site_url, module_id)
        return is_same and not self._moodles[name_of_address(site_url)].is_copy

    def has_same_quizzes(self, site_url: str, course_id: int, note: dict) -> bool:
        "@param note: Of QuizList, from the Moodle at that address"
        for quiz in find_objects(note.get('quizzes')):
            module_id = quiz.get('coursemodule')
            module = self._listed_modules.get(module_id) if isinstance(module_id, int) else None
            is_listed = module is not None and (module.course_id, module.modname, module.name) == (
                course_id,
                'quiz',
                quiz.get('name'),
            )
            if not is_listed and not self.is_same_activity(site_url, module_id):
                return False
        return True

    def _is_current(self, address: str) -> bool:
        return name_of_address(address) == name_of_address(self.moodle_url.url_for_links)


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
    @param note_of_site: What to_note() returned in earlier runs, by the address of the Moodle in config.json then. The
        one of the last run comes last.
    """
    archive = _Archive(moodle_url, core_contents, stored_courses)
    name = archive.name_of_this_moodle
    relations, names_with_note = _read_notes(note_of_site)
    # None if nothing usable is noted
    last_name = names_with_note[-1] if names_with_note else None
    is_first_run_here = last_name != name
    compared_before = set() if is_first_run_here else _read_compared_course_ids(note_of_site, name)
    # What the last run at another address left in the archive tells something about that one, but only once: later runs
    # here change it.
    to_compare = [entry for entry in archive.entries if entry.course_id not in compared_before]
    origins_of_texts = {last_name} if last_name is not None and is_first_run_here else None

    known = {current_name: _KnownMoodle() for current_name in archive.current_names}
    known[name] = _KnownMoodle(module_ids=_SharedIds(_LARGEST_ID), context_ids=_SharedIds(_LARGEST_ID))
    for other, evidence in archive.find_evidence().items():
        relations[name][other] |= evidence
    contradicted = archive.find_contradicted()
    _add_related(known, relations, contradicted, name)
    ids_of_texts = {entry.file.module_id for entry in to_compare if entry.address is None and archive.has_same(entry)}
    for other in known.keys() - {name}:
        if origins_of_texts is None or other in origins_of_texts:
            known[other] |= _KnownMoodle(module_ids=_SharedIds(later=ids_of_texts))
    _add_related(known, relations, contradicted, name)

    for other in known.keys() - archive.current_names:
        may_be_from_there = origins_of_texts is None or other in origins_of_texts
        if archive.has_sign_of_copy(to_compare, other, known[other], may_be_from_there):
            known[other] = replace(known[other], is_copy=True)
    _add_related(known, relations, contradicted, name)
    course_ids = {course_id for course_id, sections in core_contents.items() if sections}
    return FormerAddresses(
        moodle_url,
        archive.current_addresses,
        known,
        archive.listed_modules,
        compared_before | course_ids,
        is_first_run_here,
    )


class _Archive:
    "The entries of the archive beside what this Moodle lists now"

    def __init__(self, moodle_url: MoodleURL, core_contents: Mapping[int, list[dict]], stored_courses: list[Course]):
        self.name_of_this_moodle = name_of_address(moodle_url.url_for_links)
        self.listed_modules, listed_files = _read_contents(core_contents)
        self.current_addresses = {moodle_url.url_for_links.rstrip('/')}
        self.current_addresses.update(site_of(address, file) for address, file, _ in listed_files)
        self.current_names = {name_of_address(address) for address in self.current_addresses}
        self.entries = [
            _Entry(course.id, file, *_find_origin(file))
            for course in stored_courses
            if course.id in core_contents
            for file in course.files
            if not file.has_instance_id
        ]
        self._keys_of_listed_files = {key for _, _, key in listed_files}
        self._listed_modnames = {module.modname for module in self.listed_modules.values()}

    def find_evidence(self) -> dict[Hashable, _KnownMoodle]:
        "@return: By its name, each Moodle of which this one still has a file"
        addresses, module_ids, context_ids = defaultdict(set), defaultdict(_SharedIds), defaultdict(_SharedIds)
        for entry in self.entries:
            name = entry.name_of_moodle
            if name is None:
                continue
            addresses[name].add(entry.address)
            module_id, context_id = entry.file.module_id, _to_id(entry.moodle_file.path.split('/')[0])
            if _key_of_entry(entry) in self._keys_of_listed_files:
                module_ids[name].last_certain = max(module_ids[name].last_certain, module_id)
                context_ids[name].last_certain = max(context_ids[name].last_certain, context_id or 0)
            if self.has_same(entry):
                module_ids[name].later.add(module_id)
                if context_id is not None:
                    context_ids[name].later.add(context_id)
        return {
            name: _KnownMoodle(frozenset(found), module_ids[name] | _SharedIds(), context_ids[name] | _SharedIds())
            for name, found in addresses.items()
        }

    def find_contradicted(self) -> set[Hashable]:
        "@return: The names of other Moodles, because an activity has the same id there and can not be the same"
        return {
            entry.name_of_moodle
            for entry in self.entries
            if entry.address is not None and not entry.is_from_text and not self._can_be_same(entry)
        } - self.current_names

    def _can_be_same(self, entry: _Entry) -> bool:
        "In one Moodle, an id of an activity never gets another type, another course or another context."
        module = self.listed_modules.get(entry.file.module_id)
        if module is None:
            return True
        if (module.course_id, module.modname) != (entry.course_id, entry.modname):
            return False
        context_id, component = entry.moodle_file.path.split('/')[:2]
        # Files of submissions have the name of a plugin there.
        is_own_file = component == f'mod_{module.modname}'
        return not is_own_file or module.context_id in (None, context_id)

    def has_same(self, entry: _Entry) -> bool:
        "Whether this Moodle lists the activity of the entry with the same id, course, type and name"
        module = self.listed_modules.get(entry.file.module_id)
        return module is not None and (
            (module.course_id, module.name) == (entry.course_id, str(entry.file.module_name))
            and entry.modname in (module.modname, _UNKNOWN_MODNAME)
        )

    def has_sign_of_copy(
        self, entries: list[_Entry], name: Hashable, moodle: _KnownMoodle, may_have_texts: bool
    ) -> bool:
        """
        Whether both went on separately: a later activity has the same id and is another one. A teacher can also have
        given it a new name. That is a doubt too.
        @param name: Of the other Moodle
        @param may_have_texts: Whether entries without an address can come from there
        """
        newest_entries = {}
        for entry in entries:
            if entry.file.is_optional_description or entry.file.content_type in _TYPES_WITH_CURRENT_NAME:
                newest = newest_entries.get(entry.file.module_id)
                if newest is None or (entry.file.file_id or 0) >= (newest.file.file_id or 0):
                    newest_entries[entry.file.module_id] = entry
        return any(
            (may_have_texts if entry.address is None else entry.name_of_moodle == name)
            and module_id in self.listed_modules
            and module_id not in moodle.module_ids
            and (entry.modname in self._listed_modnames or entry.modname == _UNKNOWN_MODNAME)
            and not self.has_same(entry)
            for module_id, entry in newest_entries.items()
        )


def _add_related(
    known: dict[Hashable, _KnownMoodle],
    relations: Mapping[Hashable, Mapping[Hashable, _KnownMoodle]],
    contradicted: Container[Hashable],
    name: Hashable,
) -> None:
    """
    A Moodle can move several times, so also add what the known ones know, until nothing new is found.
    @param known: By name, gets the new ones
    @param relations: By the names of both Moodles, what the first one knows about the second one
    @param name: Of this Moodle
    """
    names_to_ask = list(known)
    while names_to_ask:
        asked_name = names_to_ask.pop()
        for other, relation in relations.get(asked_name, {}).items():
            if other in contradicted:
                continue
            if other == name:
                moodle = replace(known[name], addresses=known[name].addresses | relation.addresses)
            else:
                moodle = relation.seen_through(known[asked_name])
                if moodle.module_ids.last_certain == 0:
                    continue
                moodle = known.get(other, _KnownMoodle()) | moodle
            if moodle != known.get(other):
                known[other] = moodle
                names_to_ask.append(other)


def _read_notes(
    note_of_site: Mapping[str, dict],
) -> tuple[dict[Hashable, dict[Hashable, _KnownMoodle]], list[Hashable]]:
    """
    @return: By the names of both, what the first Moodle knows about the second one. Each one knows the other. And the
        names of those with a usable note, in the given order
    """
    relations = defaultdict(lambda: defaultdict(_KnownMoodle))
    names_with_note = {}
    for site_url, note in note_of_site.items():
        site_name = name_of_address(site_url)
        for noted in find_objects(note.get('moodles')):
            addresses_of_name = defaultdict(set)
            for address in _values(noted, 'addresses'):
                if isinstance(address, str):
                    addresses_of_name[name_of_address(address)].add(address.rstrip('/'))
            moodle = _KnownMoodle(
                frozenset(),
                _read_shared_ids(noted, 'last_module_id', 'later_module_ids'),
                _read_shared_ids(noted, 'last_context_id', 'later_context_ids'),
                noted.get('is_copy') is not False,
            )
            if moodle.module_ids.last_certain <= 0:
                # Damaged
                continue
            for name, addresses in addresses_of_name.items():
                if None not in (name, site_name):
                    names_with_note.pop(site_name, None)
                    names_with_note[site_name] = None
                    relations[site_name][name] |= replace(moodle, addresses=frozenset(addresses))
                    relations[name][site_name] |= replace(moodle, addresses=frozenset({_without_password(site_url)}))
    return relations, list(names_with_note)


def _read_shared_ids(noted: dict, key_of_last: str, key_of_later: str) -> _SharedIds:
    last_certain = noted.get(key_of_last)
    later = {id_ for id_ in _values(noted, key_of_later) if isinstance(id_, int)}
    return _SharedIds(last_certain if isinstance(last_certain, int) else 0, later)


def _read_compared_course_ids(note_of_site: Mapping[str, dict], name: Hashable) -> set[int]:
    return {
        course_id
        for site_url, note in note_of_site.items()
        if name_of_address(site_url) == name
        for course_id in _values(note, 'compared_course_ids')
        if isinstance(course_id, int)
    }


def _read_contents(
    core_contents: Mapping[int, list[dict]],
) -> tuple[dict[int, _ListedModule], list[tuple[str, PluginFile, tuple]]]:
    "@return: The activities by their id, and the address, the file and the key of each file"
    modules, files = {}, []
    for course_id, sections in core_contents.items():
        for module in (module for section in find_objects(sections) for module in find_objects(section.get('modules'))):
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
            for content in find_objects(module.get('contents')):
                address = content.get('fileurl')
                moodle_file = parse_pluginfile_url(address)
                if moodle_file is not None and content.get('type') == 'file' and not content.get('isexternalfile'):
                    key = _key_of_values(
                        course_id, module_id, moodle_file, get_file_size(content), get_file_time(content)
                    )
                    files.append((address, moodle_file, key))
    return modules, [file for file in files if file[2] is not None]


def _find_origin(entry: File) -> tuple[str | None, PluginFile | None]:
    "@return: The address of the Moodle and the file there, None if the entry is no file of a Moodle"
    moodle_file = find_copied_file(entry)
    return (None, None) if moodle_file is None else (site_of(entry.content_fileurl, moodle_file), moodle_file)


def _key_of_entry(entry: _Entry) -> tuple | None:
    file = entry.file
    return _key_of_values(
        entry.course_id, file.module_id, entry.moodle_file, file.content_filesize, file.content_timemodified
    )


def _key_of_values(course_id: int, module_id: int, moodle_file: PluginFile, size: int, time: int) -> tuple | None:
    is_certain = all(isinstance(value, int) and value > 0 for value in (module_id, size, time))
    return (course_id, module_id, moodle_file.path, size, time) if is_certain else None


def site_of(address: str, moodle_file: PluginFile) -> str:
    "@return: Without a slash at the end"
    return f'{urlsplit(address).scheme}://{moodle_file.site}'.rstrip('/')


def parse_site(address: str) -> MoodleURL:
    scheme, _, site = address.partition('://')
    domain, _, path = site.partition('/')
    return MoodleURL(scheme.lower() == 'http', domain, f'/{path}/' if path.strip('/') else '/')


@lru_cache(maxsize=1000)
def name_of_address(address: str) -> Hashable | None:
    "@return: Equal for all addresses of one Moodle, see is_same_moodle(). None if there can be no such address"
    try:
        name = name_of(parse_site(address.rstrip('/')))
    except ValueError:
        return None
    host = name[0]
    return name if host else None


def _find_module_id(link: str, path: str) -> int | None:
    "@return: None if the link does not lead to an activity"
    if not _ACTIVITY_PAGE.fullmatch(path):
        return None
    return _to_id(parse_qs(urlsplit(link).query).get('id', [''])[0])


def _to_id(text: str) -> int | None:
    return int(text) if text.isascii() and text.isdecimal() and len(text) < len(str(_LARGEST_ID)) else None


def _without_password(site_url: str) -> str:
    return parse_site(site_url.rstrip('/')).url_for_links.rstrip('/')


def _values(note: dict, key: str) -> list:
    values = note.get(key)
    return values if isinstance(values, list) else []
