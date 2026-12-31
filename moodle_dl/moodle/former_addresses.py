"""
Decides which other addresses in the archive are former ones of this Moodle, and which activities are the same there and
here. A folder can also have files of another Moodle, so an address needs two things: a file that this Moodle still
lists, and no other Moodle that answers there. A copy of a Moodle has the same files too, but its original goes on.
"""

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable, Container, Hashable, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from typing import NamedTuple
from urllib.parse import urlsplit

from moodle_dl.moodle.answer_fields import find_objects, get_file_size, get_file_time
from moodle_dl.moodle.hosts import name_of_address, parse_site
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE, PluginFile, find_copied_file, parse_pluginfile_url
from moodle_dl.moodle.question_to_old_address import OldAddressAnswer
from moodle_dl.moodle.quiz_list import NAME_OF_NOTE as NOTE_OF_QUIZZES
from moodle_dl.types import Course, File, MoodleURL

NAME_OF_NOTE = 'former addresses'

# The description of a link or of an activity that is only saved as a page
_UNKNOWN_MODNAME = 'url_description'
_NO_LIMIT = 2**63 - 1
_SECONDS_UNTIL_ASKED_AGAIN = 24 * 60 * 60
# Of an address that never answers like a Moodle
_MOST_QUESTIONS = 5

AskAddress = Callable[[MoodleURL, list[MoodleURL]], Awaitable[OldAddressAnswer]]


@dataclass(frozen=True)
class _Relation:
    "What one Moodle knows about the Moodle at another name, whatever the scheme and `www.` in its address are"

    answer: OldAddressAnswer = OldAddressAnswer.UNKNOWN
    asked_at: int = 0
    # Since the last run at another address
    questions: int = 0
    # The first activity that can not be the same there and here. Moodle counts ids up, so nothing after it counts.
    first_other_id: int = _NO_LIMIT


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


class FormerAddresses:
    def __init__(
        self,
        moodle_url: MoodleURL,
        current_addresses: set[str],
        addresses: Iterable[str] = (),
        first_other_ids: Mapping[Hashable, int] | None = None,
        listed_modules: Mapping[int, _ListedModule] | None = None,
        renamed_ids: Container[int] = (),
        note: dict | None = None,
        has_just_moved: bool = False,
    ):
        """
        @param current_addresses: Without a slash at the end. A Moodle can name itself in another way than config.json.
        @param addresses: The former ones, also those that only have another scheme or `www.`
        @param first_other_ids: See _Relation, by the names of the former Moodles
        @param renamed_ids: Activities that have another name in the archive. They can also be other ones.
        @param note: For the next runs
        @param has_just_moved: Whether the last run was at a former address
        """
        self.moodle_url = moodle_url
        self.current_addresses = current_addresses
        self.addresses = sorted(set(addresses) - current_addresses)
        self.note = note or {}
        self.has_just_moved = has_just_moved
        # In the Moodle itself, every activity is the same.
        self._first_other_ids = {name_of_address(address): _NO_LIMIT for address in current_addresses}
        self._first_other_ids |= first_other_ids or {}
        self._listed_modules = listed_modules or {}
        self._renamed_ids = renamed_ids

    def is_known(self, address: str) -> bool:
        return name_of_address(address) in self._first_other_ids

    def is_same_activity(self, address: str, module_id: int) -> bool:
        "@param address: Of the Moodle where an activity had this course module id"
        # What the database has can be of any type.
        return isinstance(module_id, int) and module_id < self._first_other_ids.get(name_of_address(address), 0)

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
        return self.is_same_activity(site_url, module_id) and module_id not in self._renamed_ids

    def has_same_quizzes(self, site_url: str, course_id: int, note: dict) -> bool:
        "@param note: Of QuizList, from the Moodle at that address"
        for quiz in find_objects(note.get('quizzes')):
            module_id = quiz.get('coursemodule')
            if not self.is_same_activity(site_url, module_id):
                return False
            module = self._listed_modules.get(module_id)
            if module is not None and module[:3] != (course_id, 'quiz', quiz.get('name')):
                return False
        return True


async def find_former_addresses(
    moodle_url: MoodleURL,
    core_contents: Mapping[int, list[dict]],
    stored_courses: list[Course],
    note_of_site: Mapping[str, dict],
    ask: AskAddress,
    now: int,
) -> FormerAddresses:
    """
    @param core_contents: The sections of each course as Moodle lists them now
    @param stored_courses: The archive
    @param note_of_site: FormerAddresses.note of earlier runs, by the address of the Moodle in config.json then. The one
        of the last run comes last.
    @param ask: See ask_old_address(). It gets only addresses that are probably former ones, and those of today.
    @param now: In Unix seconds
    """
    name = name_of_address(moodle_url.url_for_links)
    archive = _Archive(moodle_url, core_contents, stored_courses)
    notes = _Notes(note_of_site)
    is_first_run_here = notes.last_name != name
    evidence = archive.find_evidence()
    addresses = notes.addresses | archive.addresses
    others = notes.find_related({name, *evidence}) - archive.current_names

    async def ask_again(other: Hashable) -> _Relation:
        relation = notes.relation_of(name, other)
        if not _has_to_be_asked(relation, is_first_run_here, now):
            return relation
        # Of several, the one with https
        address = parse_site(max(address for address in addresses if name_of_address(address) == other))
        answer = await ask(address, [parse_site(current) for current in archive.current_addresses])
        questions = 1 if is_first_run_here else relation.questions + 1
        return replace(relation, answer=answer, asked_at=now, questions=questions)

    relations = dict(zip(others, await asyncio.gather(*map(ask_again, others)), strict=True))
    for other, relation in relations.items():
        first_other_id = min(relation.first_other_id, archive.find_first_other_id(other))
        relations[other] = replace(relation, first_other_id=first_other_id)

    known: dict[Hashable, int] = {}
    by_certainty = sorted(
        relations, key=lambda other: (relations[other].answer is OldAddressAnswer.MOVED_HERE, notes.place_of(other))
    )
    for other in reversed(by_certainty):
        seen_from_all = [relations[other], *(notes.relation_of(former, other) for former in known)]
        is_other_moodle = any(relation.answer is OldAddressAnswer.OTHER_MOODLE for relation in seen_from_all)
        if not is_other_moodle and archive.find_first_other_file(other) > evidence.get(other, 0):
            known[other] = min(relation.first_other_id for relation in seen_from_all)

    names_of_today = archive.current_names | known.keys()
    return FormerAddresses(
        moodle_url,
        archive.current_addresses,
        [address for address in addresses if name_of_address(address) in names_of_today],
        known,
        archive.listed_modules,
        archive.find_renamed_ids(known),
        _to_note(relations, addresses),
        has_just_moved=is_first_run_here and bool(known),
    )


def _has_to_be_asked(relation: _Relation, is_first_run_here: bool, now: int) -> bool:
    if relation.answer is OldAddressAnswer.OTHER_MOODLE:
        # Two Moodles that ran at the same time never become one.
        return False
    if is_first_run_here or relation.questions == 0:
        return True
    return (
        relation.answer is OldAddressAnswer.UNKNOWN
        and relation.questions < _MOST_QUESTIONS
        # The clock can have been wrong.
        and abs(now - relation.asked_at) >= _SECONDS_UNTIL_ASKED_AGAIN
    )


class _Archive:
    "The entries of the archive beside what this Moodle lists now"

    def __init__(self, moodle_url: MoodleURL, core_contents: Mapping[int, list[dict]], stored_courses: list[Course]):
        self.listed_modules, listed_files = _read_contents(core_contents)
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
        self._keys_of_listed_files = {key for _, _, key in listed_files}
        self._listed_modnames = {module.modname for module in self.listed_modules.values()}
        self._first_other_ids = self._find_first_other_ids()

    def find_evidence(self) -> dict[Hashable, int]:
        "@return: By its name, each Moodle of which this one still lists a file, with the last activity that has one"
        found = defaultdict(int)
        for entry in self._entries:
            if entry.address is not None and _key_of_entry(entry) in self._keys_of_listed_files:
                name = name_of_address(entry.address)
                found[name] = max(found[name], entry.file.module_id)
        return found

    def find_first_other_id(self, name: Hashable) -> int:
        """
        Texts do not tell where they come from. If they come from another Moodle, less is the same than could be, and
        never more.
        """
        return min(self.find_first_other_file(name), self._first_other_ids.get(None, _NO_LIMIT))

    def find_first_other_file(self, name: Hashable) -> int:
        return self._first_other_ids.get(name, _NO_LIMIT)

    def _find_first_other_ids(self) -> dict[Hashable | None, int]:
        "@return: By the name of the Moodle, None for texts, the first activity that is certainly another one here"
        found = {}
        for entry in self._entries:
            module = self._find_listed_module(entry)
            if module is not None and not self._can_be_same(entry, module):
                name = None if entry.is_from_text else name_of_address(entry.address)
                found[name] = min(entry.file.module_id, found.get(name, _NO_LIMIT))
        return found

    def find_renamed_ids(self, former_names: Container[Hashable]) -> set[int]:
        """
        @param former_names: Of what this Moodle was before
        @return: Activities that got another name since the archive has them, or that are other ones in a copy. A file
            of a former address of a later activity with the same name proves that they are only renamed.
        """
        names = defaultdict(set)
        last_proven_id = 0
        for entry in self._entries:
            module = self._find_listed_module(entry)
            if module is None:
                continue
            module_id, name = entry.file.module_id, str(entry.file.module_name)
            names[module_id].add(name)
            is_former_file = not entry.is_from_text and name_of_address(entry.address) in former_names
            if is_former_file and (entry.modname, name) == (module.modname, module.name):
                last_proven_id = max(last_proven_id, module_id)
        return {
            module_id
            for module_id in names
            if module_id > last_proven_id and self.listed_modules[module_id].name not in names[module_id]
        }

    def _find_listed_module(self, entry: _Entry) -> _ListedModule | None:
        module_id = entry.file.module_id
        return self.listed_modules.get(module_id) if isinstance(module_id, int) else None

    def _can_be_same(self, entry: _Entry, module: _ListedModule) -> bool:
        "In one Moodle, an id of an activity never gets another type, another course or another context."
        # Nobody knows whether a type that this Moodle does not list is one, because older versions had others too.
        has_other_type = entry.modname != module.modname and entry.modname in self._listed_modnames
        has_other_context = None not in (entry.context_id, module.context_id) and entry.context_id != module.context_id
        return entry.course_id == module.course_id and not has_other_type and not has_other_context


class _Notes:
    "What earlier runs have noted"

    def __init__(self, note_of_site: Mapping[str, dict]):
        self.addresses: set[str] = set()
        # By the names of both Moodles, what the first one knows about the second one. That of the last run is the last.
        self._relations: dict[Hashable, dict[Hashable, _Relation]] = {}
        for site_url, note in note_of_site.items():
            site_name = name_of_address(site_url)
            if site_name is None:
                continue
            self.addresses.add(_without_password(site_url))
            self._relations[site_name] = self._relations.pop(site_name, {})
            for noted in find_objects(note.get('moodles')):
                relation = _read_relation(noted)
                for address in _read_addresses(noted):
                    self.addresses.add(address)
                    self._relations[site_name][name_of_address(address)] = relation

    @property
    def last_name(self) -> Hashable | None:
        return next(reversed(self._relations), None)

    def place_of(self, name: Hashable) -> int:
        "@return: Larger for a later run, -1 without a note"
        return list(self._relations).index(name) if name in self._relations else -1

    def relation_of(self, name: Hashable, other: Hashable) -> _Relation:
        "What the first one knows. Whether they are two Moodles, and what is the same in both, counts for each one."
        relation = self._relations.get(name, {}).get(other, _Relation())
        back = self._relations.get(other, {}).get(name, _Relation())
        are_two = OldAddressAnswer.OTHER_MOODLE in (relation.answer, back.answer)
        return replace(
            relation,
            answer=OldAddressAnswer.OTHER_MOODLE if are_two else relation.answer,
            first_other_id=min(relation.first_other_id, back.first_other_id),
        )

    def find_related(self, names: set[Hashable]) -> set[Hashable]:
        """
        @return: These, and all that were ever compared with them. An unchanged file keeps the address where it was
            found first, so it can be the only sign of a copy that has moved.
        """
        found, to_follow = set(names), list(names)
        while to_follow:
            name = to_follow.pop()
            noted_by = {other for other, relations in self._relations.items() if name in relations}
            new = (noted_by | self._relations.get(name, {}).keys()) - found
            found |= new
            to_follow += new
        return found


def _to_note(relations: Mapping[Hashable, _Relation], addresses: Iterable[str]) -> dict:
    moodles = [
        {
            'addresses': sorted(address for address in addresses if name_of_address(address) == name),
            'answer': str(relation.answer),
            'asked_at': relation.asked_at,
            'questions': relation.questions,
            'first_other_id': relation.first_other_id,
        }
        for name, relation in relations.items()
    ]
    return {'moodles': sorted(moodles, key=lambda moodle: moodle['addresses'])}


def _read_relation(noted: dict) -> _Relation:
    answer = noted.get('answer')
    numbers = {
        key: noted[key]
        for key in ('asked_at', 'questions', 'first_other_id')
        if isinstance(noted.get(key), int) and noted[key] >= 0
    }
    is_known = isinstance(answer, str) and answer in list(OldAddressAnswer)
    return _Relation(answer=OldAddressAnswer(answer) if is_known else OldAddressAnswer.UNKNOWN, **numbers)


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
