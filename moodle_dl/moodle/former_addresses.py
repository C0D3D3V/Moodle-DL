"""
Decides which other addresses in the archive are former ones of this Moodle. A folder can also have files of another
Moodle or of a copy, so this Moodle must still list a file that the archive has from there.

- Texts, links and files are then compared as if the Moodle had stayed, except if the server there says that it is
  another Moodle. A server that does not answer is no obstacle, because a text that is equal hides nothing new.
- Answers, for example a submission, are used only if the old address itself leads to this Moodle. Otherwise the
  submission of a copy could hide that of the student, so this Moodle is asked again, which logs one more view.

An address is asked once after each change of the address.
"""

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable, Hashable, Iterable, Iterator, Mapping, Set
from dataclasses import dataclass
from functools import cached_property
from typing import NamedTuple
from urllib.parse import urlsplit

from moodle_dl.moodle.answer_fields import find_objects, get_file_size, get_file_time
from moodle_dl.moodle.hosts import name_of_address, parse_site
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE, PluginFile, find_copied_file, parse_pluginfile_url
from moodle_dl.moodle.question_to_old_address import OldAddressAnswer
from moodle_dl.types import Course, File, MoodleURL

AskAddress = Callable[[MoodleURL, list[MoodleURL]], Awaitable[OldAddressAnswer]]


class _ListedModule(NamedTuple):
    course_id: int
    modname: str
    name: str
    # None if the Moodle does not tell it
    context_id: str | None


class _Entry(NamedTuple):
    "An entry of the archive"

    course_id: int
    file: File
    # None if it does not tell where it comes from, like a text
    address: str | None
    moodle_file: PluginFile | None

    @property
    def is_from_text(self) -> bool:
        "Whether it is a text, or a file in one. A text can also show files of another Moodle."
        return self.address is None or self.file.content_type == EMBEDDED_FILE_TYPE

    @property
    def modname(self) -> str:
        "Without the prefix of links and embedded files"
        return str(self.file.module_modname).rpartition('-')[2]

    @property
    def context_id(self) -> str | None:
        "None if the entry does not tell that of its activity, like a file that was handed in"
        if self.is_from_text:
            return None
        context_id, component = self.moodle_file.path.split('/')[:2]
        return context_id if component == f'mod_{self.modname}' else None


@dataclass(frozen=True)
class FormerAddresses:
    """
    An address has no slash at the end. The name of a Moodle is the same for all its addresses, whatever the scheme and
    `www.` are, see name_of_address().
    """

    moodle_url: MoodleURL
    # A Moodle can name itself in another way than config.json.
    current_addresses: Set[str]
    # For texts, links and files
    addresses: tuple[str, ...] = ()
    # The names of the Moodles whose answers have to be copied to the address of today in this run
    sources_of_answers: Set[Hashable] = frozenset()
    # Those of them whose answers also replace older ones of today
    sources_of_newer_answers: Set[Hashable] = frozenset()
    # Activities and courses whose answers are not copied, because the archive has another name for them. In a copy that
    # is another activity.
    renamed_ids: Set[int] = frozenset()
    # For the next runs
    note: Mapping[str, list] | None = None

    @cached_property
    def _names(self) -> set[Hashable]:
        return {name_of_address(address) for address in {*self.current_addresses, *self.addresses}}

    def is_known(self, address: str) -> bool:
        return name_of_address(address) in self._names


async def find_former_addresses(
    moodle_url: MoodleURL,
    core_contents: Mapping[int, list[dict]],
    stored_courses: list[Course],
    note_of_site: Mapping[str, dict],
    ask: AskAddress,
) -> FormerAddresses:
    """
    @param core_contents: The sections of each course as Moodle lists them now
    @param stored_courses: The archive
    @param note_of_site: FormerAddresses.note of earlier runs, by the address of the Moodle in config.json then. The one
        of the last run comes last.
    @param ask: See ask_old_address(). It gets only addresses that are probably former ones, and those of today.
    """
    name = name_of_address(moodle_url.url_for_links)
    archive = _Archive(moodle_url, core_contents, stored_courses)
    notes = _Notes(note_of_site)
    addresses = notes.addresses | archive.addresses
    is_first_run_here = next(reversed(note_of_site), None) != moodle_url.url_base
    to_ask = [
        other
        for other in notes.find_proven_names(archive.find_names_with_listed_file()) - archive.current_names
        if notes.answer_of(name, other) is not OldAddressAnswer.OTHER_MOODLE
        and (is_first_run_here or notes.answer_of(name, other) is None)
    ]

    async def ask_one(other: Hashable) -> OldAddressAnswer:
        # Of several, the one with https
        address = parse_site(max(address for address in addresses if name_of_address(address) == other))
        answer = await ask(address, [parse_site(current) for current in archive.current_addresses])
        if answer is OldAddressAnswer.MOVED_HERE and archive.has_other_activity(notes.names_of(other)):
            # A copy that was given up can lead to its original.
            return OldAddressAnswer.UNKNOWN
        return answer

    notes.add(name, dict(zip(to_ask, await asyncio.gather(*map(ask_one, to_ask)), strict=True)))
    notes.add(name, dict.fromkeys(archive.current_names - {name}, OldAddressAnswer.MOVED_HERE))
    leading_here = {
        other
        for other in to_ask
        if notes.answer_of(name, other) is OldAddressAnswer.MOVED_HERE and not notes.are_two_moodles(name, other)
    }
    # If this one has led there before, it is a move back, and what was read there is newer.
    moved_back = {other for other in leading_here if notes.answer_of(other, name) is OldAddressAnswer.MOVED_HERE}
    always_the_same = archive.current_names if is_first_run_here else set()
    same_names = {other for other in notes.names_noted_at(name) if not notes.are_two_moodles(name, other)}
    same_names |= archive.current_names
    return FormerAddresses(
        moodle_url,
        archive.current_addresses,
        tuple(
            address
            for address in sorted(addresses - archive.current_addresses)
            if name_of_address(address) in same_names
        ),
        leading_here | always_the_same,
        moved_back | always_the_same,
        archive.find_renamed_ids(),
        notes.to_note(name, addresses),
    )


class _Archive:
    "The entries of the archive beside what this Moodle lists now"

    def __init__(self, moodle_url: MoodleURL, core_contents: Mapping[int, list[dict]], stored_courses: list[Course]):
        self._listed_modules, listed_files = _read_contents(core_contents)
        self.current_addresses = {moodle_url.url_for_links.rstrip('/')}
        self.current_addresses.update(site_of(address, file) for address, file, _ in listed_files)
        self.current_names = {name_of_address(address) for address in self.current_addresses}
        self._entries = [
            _Entry(course.id, file, *_find_origin(file))
            for course in stored_courses
            for file in course.files
            if not file.has_instance_id
        ]
        self.addresses = {entry.address for entry in self._entries if entry.address is not None}
        keys_of_listed_files = {key for _, _, key in listed_files}
        self._entries_of_listed_files = [
            entry
            for entry in self._entries
            if entry.address is not None and _key_of_entry(entry) in keys_of_listed_files
        ]
        self._listed_modnames = {module.modname for module in self._listed_modules.values()}

    def find_names_with_listed_file(self) -> set[Hashable]:
        "@return: The name of each Moodle of which this one still lists a file"
        return {name_of_address(entry.address) for entry in self._entries_of_listed_files}

    def has_other_activity(self, names: Set[Hashable]) -> bool:
        """
        @param names: All of one Moodle
        @return: Whether an activity there is certainly another one here. A text does not tell where it comes from, so
            it counts too.
        """
        return any(
            not self._can_be_same(entry, module)
            for entry, module in self._find_listed_entries()
            if entry.is_from_text or name_of_address(entry.address) in names
        )

    def find_renamed_ids(self) -> set[int]:
        """
        @return: The listed activities that the archive has only with another name, and the courses of such quizzes,
            because the answer about quizzes belongs to a course. Without those before the last file of a former address
            that is still listed: Moodle counts ids up, so they are older than any copy.
        """
        proven_ids = [
            entry.file.module_id
            for entry in self._entries_of_listed_files
            if name_of_address(entry.address) not in self.current_names
        ]
        last_proven_id = max(proven_ids, default=0)
        names = defaultdict(set)
        for entry, _ in self._find_listed_entries():
            names[entry.file.module_id].add(str(entry.file.module_name))
        renamed = {
            id_
            for id_, names_of_id in names.items()
            if id_ > last_proven_id and self._listed_modules[id_].name not in names_of_id
        }
        modules = map(self._listed_modules.get, renamed)
        return renamed | {module.course_id for module in modules if module.modname == 'quiz'}

    def _find_listed_entries(self) -> Iterator[tuple[_Entry, _ListedModule]]:
        for entry in self._entries:
            module_id = entry.file.module_id
            # What the database has can be of any type.
            module = self._listed_modules.get(module_id) if isinstance(module_id, int) else None
            if module is not None:
                yield entry, module

    def _can_be_same(self, entry: _Entry, module: _ListedModule) -> bool:
        "In one Moodle, an id of an activity never gets another type, another course or another context."
        # Nobody knows whether a type that this Moodle does not list is one, because older versions had others too.
        has_other_type = entry.modname != module.modname and entry.modname in self._listed_modnames
        has_other_context = None not in (entry.context_id, module.context_id) and entry.context_id != module.context_id
        return entry.course_id == module.course_id and not has_other_type and not has_other_context


class _Notes:
    "What the servers have answered in all runs. Each Moodle stands here with its name."

    def __init__(self, note_of_site: Mapping[str, dict]):
        self.addresses: set[str] = set()
        # By the name of the Moodle of a run, what was answered at each other one
        self._answers: dict[Hashable, dict[Hashable, OldAddressAnswer]] = defaultdict(dict)
        for site_url, note in note_of_site.items():
            site_name = name_of_address(site_url)
            if site_name is None:
                continue
            self.addresses.add(_without_password(site_url))
            for noted in find_objects(note.get('moodles')):
                answer = noted.get('answer')
                is_answer = isinstance(answer, str) and answer in list(OldAddressAnswer)
                for address in _read_addresses(noted) if is_answer else ():
                    self.addresses.add(address)
                    self._answers[site_name][name_of_address(address)] = OldAddressAnswer(answer)

    def add(self, name: Hashable, answers: Mapping[Hashable, OldAddressAnswer]) -> None:
        self._answers[name] |= answers

    def answer_of(self, name: Hashable, other: Hashable) -> OldAddressAnswer | None:
        "@return: What the other one answered in a run at the first one. Two Moodles never become one, in no direction."
        answer = self._answers.get(name, {}).get(other)
        answer_back = self._answers.get(other, {}).get(name)
        return OldAddressAnswer.OTHER_MOODLE if answer_back is OldAddressAnswer.OTHER_MOODLE else answer

    def names_noted_at(self, name: Hashable) -> Set[Hashable]:
        return self._answers.get(name, {}).keys()

    def names_of(self, name: Hashable) -> set[Hashable]:
        "@return: The Moodle itself, and all that led there"
        noted = self.names_noted_at(name)
        return {name, *(other for other in noted if self.answer_of(name, other) is OldAddressAnswer.MOVED_HERE)}

    def are_two_moodles(self, name: Hashable, other: Hashable) -> bool:
        "Also if only former names of them were ever compared"
        return any(
            self.answer_of(one, two) is OldAddressAnswer.OTHER_MOODLE
            for one in self.names_of(name)
            for two in self.names_of(other)
        )

    def find_proven_names(self, names_with_listed_file: Set[Hashable]) -> set[Hashable]:
        """
        @return: These, and each Moodle that listed a file of them too. An unchanged file keeps the address where it was
            found first, so after several moves it is the only sign of those between.
        """
        between = {name for name in self._answers if names_with_listed_file & {name, *self.names_noted_at(name)}}
        return between | names_with_listed_file

    def to_note(self, name: Hashable, addresses: Iterable[str]) -> dict[str, list]:
        addresses_of = defaultdict(list)
        for address in sorted(addresses):
            addresses_of[name_of_address(address)].append(address)
        moodles = [
            {'addresses': addresses_of[other], 'answer': str(answer)}
            for other, answer in self._answers[name].items()
            if other in addresses_of
        ]
        return {'moodles': sorted(moodles, key=lambda moodle: moodle['addresses'])}


def _read_addresses(noted: dict) -> Iterator[str]:
    addresses = noted.get('addresses')
    for address in addresses if isinstance(addresses, list) else []:
        if isinstance(address, str) and name_of_address(address) is not None:
            yield address.rstrip('/')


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


def _without_password(site_url: str) -> str:
    return parse_site(site_url).url_for_links.rstrip('/')
