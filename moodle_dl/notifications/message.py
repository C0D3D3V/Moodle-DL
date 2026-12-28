"""A message for the user, before a channel writes it. The texts are translated and shortened, but not escaped."""

from dataclasses import dataclass, field, replace
from enum import Enum, auto

from moodle_dl.notifications.news import State


class MessageKind(Enum):
    CHANGES = auto()
    PROBLEM = auto()
    TEST = auto()


@dataclass(frozen=True)
class Link:
    text: str
    address: str


@dataclass(frozen=True)
class Entry:
    name: str
    # For channels with one line per entry, for example "moved, was in Week 1"
    note: str = ''
    # For channels with room for a second line
    place: str = ''
    place_and_note: str = ''
    state: State | None = None
    state_name: str = ''
    # Only if the texts are complete
    text: str = ''


@dataclass(frozen=True)
class Group:
    "The changes of a course, or the files with the same problem."

    heading: str = ''
    address: str = ''
    entries: list[Entry] = field(default_factory=list)
    # For example "and 12 more"
    more: str = ''
    advice: str = ''


@dataclass(frozen=True)
class Message:
    kind: MessageKind
    # One line
    title: str
    # One line that says the most important thing after the title
    preview: str
    paragraphs: list[str] = field(default_factory=list)
    groups: list[Group] = field(default_factory=list)
    more: str = ''
    # The text of a post or page that is the only news
    text: str = ''
    text_note: str = ''
    link: Link | None = None
    # Only for mails
    hint: str = ''
    advice: str = ''
    technical_heading: str = ''
    technical_text: str = ''
    log_note: str = ''


@dataclass(frozen=True)
class Room:
    "How much a message of a channel shows. None means everything."

    entries_in_few_courses: int | None
    entries_in_many_courses: int | None
    courses: int | None
    files_per_problem: int | None
    text_length: int | None
    # With more than two courses, show only how many changes each course has
    counts_many_courses: bool = False

    def with_complete_lists(self) -> 'Room':
        return replace(
            self,
            entries_in_few_courses=None,
            entries_in_many_courses=None,
            courses=None,
            files_per_problem=None,
            counts_many_courses=False,
        )

    def with_complete_texts(self) -> 'Room':
        return replace(self, text_length=None)

    def smaller(self) -> 'Room | None':
        "Half of everything that is limited, None if nothing gets smaller."

        def half(number: int | None) -> int | None:
            return number if number is None else max(1, number // 2)

        room = replace(
            self,
            entries_in_few_courses=half(self.entries_in_few_courses),
            entries_in_many_courses=half(self.entries_in_many_courses),
            courses=half(self.courses),
            files_per_problem=half(self.files_per_problem),
            text_length=half(self.text_length),
        )
        return None if room == self else room
