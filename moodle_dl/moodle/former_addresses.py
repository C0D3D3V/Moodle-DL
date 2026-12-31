"""
Decides which other addresses in the archive are former ones of this Moodle, and which activities are the same there and
here. A folder can also have files of another Moodle, so without evidence the answer is no.

A university can also copy its Moodle and use both. Moodle counts ids up, so everything up to the last activity that is
the same there and here is older than the copy. Nothing newer counts as the same.
"""

import re
from collections import defaultdict
from collections.abc import Container, Hashable, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

from moodle_dl.moodle.answer_fields import find_objects, get_file_size, get_file_time
from moodle_dl.moodle.hosts import name_of
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE, PluginFile, find_copied_file, parse_pluginfile_url
from moodle_dl.moodle.quiz_list import NAME_OF_NOTE as NOTE_OF_QUIZZES
from moodle_dl.types import Course, File, MoodleURL

NAME_OF_NOTE = 'former addresses'

# The description of a link or of an activity that is only saved as a page
_UNKNOWN_MODNAME = 'url_description'
_ACTIVITY_PAGE = re.compile(r'mod/\w+/view\.php')
_LARGEST_ID = 2**63 - 1


class _Activity(NamedTuple):
    "As an entry of the archive describes it"

    module_id: int
    course_id: int
    modname: str
    name: str
    # None if the entry does not tell it, like a text or a file that was handed in
    context_id: str | None


@dataclass(frozen=True)
class _KnownMoodle:
    "What one Moodle knows about the Moodle at another name, whatever the scheme and `www.` in its address are"

    # As the archive has them, without a slash at the end
    addresses: frozenset[str] = frozenset()
    # Up to these ids, activities and contexts are the same in both. 0 if nothing is.
    last_module_id: int = 0
    last_context_id: int = 0
    # Newer activities of the other one that this one has not listed yet, for example because they are hidden. The
    # archive forgets them.
    not_listed: frozenset[_Activity] = frozenset()

    def __or__(self, other: '_KnownMoodle') -> '_KnownMoodle':
        return _KnownMoodle(
            self.addresses | other.addresses,
            max(self.last_module_id, other.last_module_id),
            max(self.last_context_id, other.last_context_id),
            self.not_listed | other.not_listed,
        )

    def seen_through(self, between: '_KnownMoodle') -> '_KnownMoodle':
        "@param between: The Moodle that knows this one. Only what is the same in all three counts."
        return replace(
            self,
            last_module_id=min(self.last_module_id, between.last_module_id),
            last_context_id=min(self.last_context_id, between.last_context_id),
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
        "Whether it is a text, or a file in one. A text can also show files of another Moodle."
        return self.address is None or self.file.content_type == EMBEDDED_FILE_TYPE

    @property
    def modname(self) -> str:
        "Without the prefix of links and embedded files"
        return str(self.file.module_modname).rpartition('-')[2]

    @property
    def activity(self) -> _Activity:
        context_id = None
        if not self.is_from_text:
            context_of_file, component = self.moodle_file.path.split('/')[:2]
            if component == f'mod_{self.modname}':
                context_id = context_of_file
        return _Activity(self.file.module_id, self.course_id, self.modname, str(self.file.module_name), context_id)


class FormerAddresses:
    def __init__(
        self,
        moodle_url: MoodleURL,
        current_addresses: set[str],
        moodles: Mapping[Hashable, _KnownMoodle],
        listed_modules: Mapping[int, _ListedModule],
        shared_paths: Container[str],
        is_first_run_here: bool,
        ids_of_read_courses: Iterable[int],
    ):
        """
        @param current_addresses: Without a slash at the end. A Moodle can name itself in another way than config.json.
        @param moodles: By their names, only this Moodle and what it was before
        @param shared_paths: See _Archive.find_shared_paths()
        @param is_first_run_here: Whether the last run was at another address
        @param ids_of_read_courses: Those that no other Moodle has listed since this one did
        """
        self.moodle_url = moodle_url
        self.current_addresses = current_addresses
        self.is_first_run_here = is_first_run_here
        self._moodles = moodles
        self._listed_modules = listed_modules
        self._shared_paths = shared_paths
        self._ids_of_read_courses = sorted(ids_of_read_courses)

    @cached_property
    def addresses(self) -> list[str]:
        found = {address for moodle in self._moodles.values() for address in moodle.addresses}
        return sorted(found - self.current_addresses)

    @cached_property
    def _listed_context_ids(self) -> set[str | None]:
        return {module.context_id for module in self._listed_modules.values()}

    @property
    def has_just_moved(self) -> bool:
        "Whether the last run was at a former address"
        return self.is_first_run_here and bool(self.to_note()['moodles'])

    def to_note(self) -> dict:
        """
        @return: What is proven now, because the files that prove it can change later. Without a former address it still
            tells that this run was here, so that nobody takes its texts for those of another Moodle.
        """
        current_names = {name_of_address(address) for address in self.current_addresses}
        moodles = [
            {
                'addresses': sorted(moodle.addresses),
                'last_module_id': moodle.last_module_id,
                'last_context_id': moodle.last_context_id,
                'not_listed': [list(activity) for activity in sorted(moodle.not_listed, key=repr)],
            }
            for name, moodle in self._moodles.items()
            if name not in current_names
        ]
        return {
            'moodles': sorted(moodles, key=lambda moodle: moodle['addresses']),
            'courses': self._ids_of_read_courses,
        }

    def is_known(self, address: str) -> bool:
        return name_of_address(address) in self._moodles

    def is_same_activity(self, address: str, module_id: int) -> bool:
        "@param address: Of the Moodle where an activity had this course module id"
        moodle = self._moodles.get(name_of_address(address))
        # What the database has can be of any type.
        return moodle is not None and (
            self._is_current(address) or (isinstance(module_id, int) and module_id <= moodle.last_module_id)
        )

    def is_same_target(self, address: str, link: str, path: str) -> bool:
        """
        Whether a link leads to the same here. A teacher of a copy can also link a file or an activity that exists only
        in the original. It must be old enough, or at least listed here.
        @param address: Of the Moodle that the link leads to
        @param path: Of the link, below that address
        """
        moodle = self._moodles.get(name_of_address(address))
        if moodle is None or self._is_current(address):
            return moodle is not None
        if file := parse_pluginfile_url(link):
            context_id = file.path.split('/')[0]
            return (
                (_to_id(context_id) or _LARGEST_ID) <= moodle.last_context_id
                or context_id in self._listed_context_ids
                or file.path in self._shared_paths
            )
        module_id = _find_module_id(link, path)
        # Nobody knows it for other pages, like a discussion.
        return module_id is None or module_id <= moodle.last_module_id or module_id in self._listed_modules

    def has_same_answer(self, site_url: str, module_id: int, request: str) -> bool:
        """
        Whether what the Moodle at that address told counts here too
        @param module_id: As in AnswerStore, so it can be the id of a course
        """
        if request == NAME_OF_NOTE:
            return False
        if request == NOTE_OF_QUIZZES:
            # See has_same_quizzes()
            return self.is_known(site_url)
        return self.is_same_activity(site_url, module_id)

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


@dataclass(frozen=True)
class _Notes:
    "What earlier runs have noted"

    # By the names of both, what the first Moodle knows about the second one. Each one knows the other.
    relations: dict[Hashable, dict[Hashable, _KnownMoodle]]
    # Of the Moodles with a usable note
    names: Container[Hashable]
    # Of the Moodle of the last run, None if nothing usable is noted
    last_name: Hashable | None
    # By the course id, the name of the Moodle that listed the course last. Its texts in the archive come from there.
    name_of_course: Mapping[int, Hashable]

    def is_text_from(self, name: Hashable, course_id: int) -> bool:
        "Texts do not tell where they come from. A course that nobody has noted was read before the first note."
        if course_id in self.name_of_course:
            return self.name_of_course[course_id] == name
        return name not in self.names

    def find_courses_of(self, name: Hashable) -> set[int]:
        return {course_id for course_id, name_of_moodle in self.name_of_course.items() if name_of_moodle == name}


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
    notes = _read_notes(note_of_site)
    relations = notes.relations

    for other, evidence in archive.find_evidence().items():
        relations[name][other] |= evidence
    refuted = archive.find_refuted(_follow(relations, set(), name, archive.current_names))
    for other, moodle in _follow(relations, refuted, name, archive.current_names).items():
        if other != name:
            relations[name][other] = archive.compare_newer_activities(moodle, other, notes)
    known = _follow(relations, refuted, name, archive.current_names)
    return FormerAddresses(
        moodle_url,
        archive.current_addresses,
        known,
        archive.listed_modules,
        archive.find_shared_paths(known, notes),
        is_first_run_here=notes.last_name != name,
        ids_of_read_courses=core_contents.keys() | notes.find_courses_of(name),
    )


class _Archive:
    "The entries of the archive beside what this Moodle lists now"

    def __init__(self, moodle_url: MoodleURL, core_contents: Mapping[int, list[dict]], stored_courses: list[Course]):
        self.name_of_this_moodle = name_of_address(moodle_url.url_for_links)
        self.listed_modules, listed_files = _read_contents(core_contents)
        self._listed_course_ids = core_contents.keys()
        self.current_addresses = {moodle_url.url_for_links.rstrip('/')}
        self.current_addresses.update(site_of(address, file) for address, file, _ in listed_files)
        self.current_names = {name_of_address(address) for address in self.current_addresses}
        self.entries = [
            _Entry(course.id, file, *_find_origin(file))
            for course in stored_courses
            for file in course.files
            if not file.has_instance_id
        ]
        self._keys_of_listed_files = {key for _, _, key in listed_files}
        self._listed_modnames = {module.modname for module in self.listed_modules.values()}

    def find_evidence(self) -> dict[Hashable, _KnownMoodle]:
        "@return: By its name, each Moodle in the archive, with the last activity of which this one still has a file"
        found = defaultdict(_KnownMoodle)
        for entry in self.entries:
            if entry.address is None:
                continue
            moodle = _KnownMoodle(frozenset({entry.address}))
            if _key_of_entry(entry) in self._keys_of_listed_files:
                context_id = _to_id(entry.activity.context_id or '') or 0
                moodle = replace(moodle, last_module_id=entry.file.module_id, last_context_id=context_id)
            found[entry.name_of_moodle] |= moodle
        return found

    def compare_newer_activities(self, moodle: _KnownMoodle, name: Hashable, notes: _Notes) -> _KnownMoodle:
        """
        Find the last activity that is the same there and here. A teacher can give one another name, but in one Moodle
        an id never gets another type or course. So the first one that has is newer than the copy.
        @param name: Of the other Moodle
        @return: What is known about the other Moodle now
        """
        activities_by_id = self._collect_activities(moodle, name, notes)
        last_module_id, not_listed = moodle.last_module_id, set()
        for module_id in sorted(id_ for id_ in activities_by_id if id_ > moodle.last_module_id):
            activities, module = activities_by_id[module_id], self.listed_modules.get(module_id)
            if module is None:
                not_listed |= activities
            elif not all(self._can_be_same(activity, module) for activity in activities):
                break
            elif any(self._is_same(activity, module) for activity in activities):
                last_module_id = module_id
        return replace(
            moodle,
            last_module_id=last_module_id,
            not_listed=frozenset(activity for activity in not_listed if activity.module_id > last_module_id),
        )

    def _collect_activities(self, moodle: _KnownMoodle, name: Hashable, notes: _Notes) -> dict[int, set[_Activity]]:
        "@return: By the course module id, how the archive and the note describe the activities of the other Moodle"
        activities_by_id = defaultdict(set)
        for activity in moodle.not_listed:
            activities_by_id[activity.module_id].add(activity)
        for entry in self.entries:
            is_from_there = (
                notes.is_text_from(name, entry.course_id) if entry.is_from_text else entry.name_of_moodle == name
            )
            if is_from_there and isinstance(entry.file.module_id, int):
                activities_by_id[entry.file.module_id].add(entry.activity)
        return activities_by_id

    def find_shared_paths(self, known: Mapping[Hashable, _KnownMoodle], notes: _Notes) -> set[str]:
        """
        @param known: This Moodle and what it was before
        @return: The paths of the files that the archive has from what is the same in this Moodle. A text can keep the
            old address of a file that belongs to a course or to anything else, and that no activity lists.
        """
        last_course_ids = {name: self._find_last_shared_course_id(moodle) for name, moodle in known.items()}
        paths = set()
        for entry in self.entries:
            if entry.moodle_file is None or entry.course_id not in self._listed_course_ids:
                continue
            # An unchanged file keeps the address where it was found first, but a later Moodle has listed it too.
            for name in known.keys() & {entry.name_of_moodle, notes.name_of_course.get(entry.course_id)}:
                module_id = entry.file.module_id
                is_of_activity = isinstance(module_id, int) and module_id > 0
                if (is_of_activity and module_id <= known[name].last_module_id) or (
                    not is_of_activity and entry.course_id <= last_course_ids[name]
                ):
                    paths.add(entry.moodle_file.path)
        return paths

    def _find_last_shared_course_id(self, moodle: _KnownMoodle) -> int:
        "Moodle also counts courses up, so each one before that of a shared activity is shared."
        if moodle.last_module_id == _LARGEST_ID:
            return _LARGEST_ID
        return max(
            (module.course_id for id_, module in self.listed_modules.items() if id_ <= moodle.last_module_id), default=0
        )

    def find_refuted(self, known: Mapping[Hashable, _KnownMoodle]) -> set[Hashable]:
        """
        @return: The names of other Moodles, because an activity that must be the same can not be. A newer one refutes
            nothing: the original of a copy goes on too.
        """
        return {
            entry.name_of_moodle
            for entry in self.entries
            if not entry.is_from_text
            and entry.name_of_moodle in known
            and isinstance(entry.file.module_id, int)
            and entry.file.module_id <= known[entry.name_of_moodle].last_module_id
            and entry.file.module_id in self.listed_modules
            and not self._can_be_same(entry.activity, self.listed_modules[entry.file.module_id])
        } - self.current_names

    def _is_same(self, activity: _Activity, module: _ListedModule) -> bool:
        has_same_type = activity.modname in (module.modname, _UNKNOWN_MODNAME)
        return has_same_type and activity.name == module.name and self._can_be_same(activity, module)

    def _can_be_same(self, activity: _Activity, module: _ListedModule) -> bool:
        "In one Moodle, an id of an activity never gets another type, another course or another context."
        # Nobody knows whether a type that this Moodle does not list is one, because older versions had others too.
        has_other_type = activity.modname != module.modname and activity.modname in self._listed_modnames
        has_other_context = None not in (activity.context_id, module.context_id) and (
            activity.context_id != module.context_id
        )
        return activity.course_id == module.course_id and not has_other_type and not has_other_context


def _follow(
    relations: Mapping[Hashable, Mapping[Hashable, _KnownMoodle]],
    refuted: Container[Hashable],
    name: Hashable,
    current_names: set[Hashable],
) -> dict[Hashable, _KnownMoodle]:
    """
    A Moodle can move several times, so also ask the known ones what they know, until nothing new is found.
    @param relations: By the names of both Moodles, what the first one knows about the second one
    @param name: Of this Moodle
    @return: By their names, this Moodle and what it was before
    """
    known = {current_name: _KnownMoodle() for current_name in current_names}
    known[name] = _KnownMoodle(last_module_id=_LARGEST_ID, last_context_id=_LARGEST_ID)
    names_to_ask = list(known)
    while names_to_ask:
        asked_name = names_to_ask.pop()
        for other, relation in relations.get(asked_name, {}).items():
            if other in refuted:
                continue
            if other == name:
                moodle = replace(known[name], addresses=known[name].addresses | relation.addresses)
            else:
                moodle = relation.seen_through(known[asked_name])
                if moodle.last_module_id == 0:
                    continue
                moodle = known.get(other, _KnownMoodle()) | moodle
            if moodle != known.get(other):
                known[other] = moodle
                names_to_ask.append(other)
    return known


def _read_notes(note_of_site: Mapping[str, dict]) -> _Notes:
    "@param note_of_site: That of the last run comes last"
    relations = defaultdict(lambda: defaultdict(_KnownMoodle))
    names, last_name, name_of_course = set(), None, {}
    for site_url, note in note_of_site.items():
        site_name = name_of_address(site_url)
        is_usable = note.get('moodles') == [] and site_name is not None
        for noted in find_objects(note.get('moodles')):
            addresses_of_name = defaultdict(set)
            for address in _values(noted, 'addresses'):
                if isinstance(address, str):
                    addresses_of_name[name_of_address(address)].add(address.rstrip('/'))
            moodle = _KnownMoodle(
                last_module_id=_read_id(noted, 'last_module_id'),
                last_context_id=_read_id(noted, 'last_context_id'),
                not_listed=frozenset(_read_activities(noted)),
            )
            if moodle.last_module_id <= 0:
                # Damaged
                continue
            for name, addresses in addresses_of_name.items():
                if None not in (name, site_name):
                    is_usable = True
                    relations[site_name][name] |= replace(moodle, addresses=frozenset(addresses))
                    relations[name][site_name] |= replace(
                        moodle, addresses=frozenset({_without_password(site_url)}), not_listed=frozenset()
                    )
        if is_usable:
            names.add(site_name)
            last_name = site_name
            name_of_course.update((id_, site_name) for id_ in _values(note, 'courses') if isinstance(id_, int))
    return _Notes(relations, names, last_name, name_of_course)


def _read_id(noted: dict, key: str) -> int:
    id_ = noted.get(key)
    return id_ if isinstance(id_, int) else 0


def _read_activities(noted: dict) -> Iterator[_Activity]:
    for values in _values(noted, 'not_listed'):
        if not isinstance(values, list) or len(values) != len(_Activity._fields):
            continue
        activity = _Activity(*values)
        has_ids = isinstance(activity.module_id, int) and isinstance(activity.course_id, int)
        has_texts = isinstance(activity.modname, str) and isinstance(activity.name, str)
        if has_ids and has_texts and isinstance(activity.context_id, str | None):
            yield activity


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
