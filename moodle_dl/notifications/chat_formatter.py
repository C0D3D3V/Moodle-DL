"""Writes a message as lines of text and splits it where the channel does not take more."""

import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum, auto

from moodle_dl.notifications.message import Message, MessageKind


class Style(Enum):
    PLAIN = auto()
    BOLD = auto()
    COURSE = auto()
    ENTRY = auto()
    QUOTE = auto()
    CODE = auto()
    LINK = auto()


@dataclass(frozen=True)
class Line:
    text: str
    style: Style = Style.PLAIN
    address: str = ''


EMPTY_LINE = Line('')


def utf16_length(text: str) -> int:
    return len(text.encode('utf-16-le', errors='replace')) // 2


class ChatFormatter(ABC):
    "A subclass says how a chat writes bold text, links and quotes, and how it escapes the text of others."

    WARNING_SIGN = '⚠️ '

    @abstractmethod
    def escape(self, text: str) -> str: ...

    @abstractmethod
    def bold(self, escaped_text: str) -> str: ...

    @abstractmethod
    def link(self, escaped_text: str, address: str) -> str:
        "@return: Empty if the channel has another place for a link"

    def course_heading(self, escaped_name: str, _address: str) -> str:
        return self.bold(escaped_name)

    def quote(self, escaped_text: str) -> str:
        return '\n'.join(f'> {line}' for line in escaped_text.split('\n'))

    def code(self, text: str) -> str:
        return self.escape(text)

    def title(self, message: Message) -> str:
        sign = self.WARNING_SIGN if message.kind == MessageKind.PROBLEM else ''
        return sign + self.bold(self.escape(message.title))

    def write(self, message: Message, max_length: int, measure: Callable[[str], int], has_title: bool) -> list[str]:
        """
        @param measure: The length of a text as the channel counts it
        @param has_title: Whether the title is the first line of the text
        @return: The texts, each with at most max_length
        """
        head = self.title(message) + '\n\n' if has_title else ''
        texts: list[str] = []
        current: list[Line] = []

        def fits(lines: list[Line]) -> bool:
            return measure((head if not texts else '') + self._render(lines)) <= max_length

        def finish() -> None:
            text = self._render(current)
            if not texts:
                text = (head + text).strip()
            if text:
                texts.append(text)
            current.clear()

        waiting = self._lines_of(message)[::-1]
        while waiting:
            line = waiting.pop()
            if fits([*current, line]):
                current.append(line)
            elif any(other != EMPTY_LINE for other in current) or (head and not texts):
                finish()
                waiting.append(line)
            else:
                current.clear()
                start, rest = _split_line(line, lambda part: fits([part]))
                current.append(start)
                waiting.append(rest)
        finish()
        return texts

    def _render(self, lines: list[Line]) -> str:
        parts = []
        quote: list[str] = []
        for line in [*lines, EMPTY_LINE]:
            if line.style == Style.QUOTE:
                quote.append(line.text)
                continue
            if quote:
                parts.append(self.quote(self.escape('\n'.join(quote).strip('\n'))))
                quote = []
            parts.append(self._render_line(line))
        return re.sub('\n{3,}', '\n\n', '\n'.join(parts)).strip('\n')

    def _render_line(self, line: Line) -> str:
        if line.style == Style.CODE:
            return self.code(line.text)
        text = self.escape(line.text)
        if line.style == Style.BOLD:
            return self.bold(text)
        if line.style == Style.COURSE:
            return self.course_heading(text, line.address)
        if line.style == Style.ENTRY:
            return f'- {text}'
        return self.link(text, line.address) if line.style == Style.LINK else text

    def _lines_of(self, message: Message) -> list[Line]:
        lines = []
        for paragraph in message.paragraphs:
            lines += [Line(paragraph), EMPTY_LINE]
        if message.text:
            lines += _quoted(message.text)
            if message.text_note:
                lines.append(Line(message.text_note))
            lines.append(EMPTY_LINE)
        for group in message.groups:
            # A group with only a heading is one line of a list.
            is_list_of_courses = not group.entries
            if group.heading and is_list_of_courses:
                lines.append(Line(group.heading))
                continue
            if group.heading:
                is_course = message.kind == MessageKind.CHANGES
                lines.append(Line(group.heading, Style.COURSE if is_course else Style.BOLD, group.address))
            entries_of_place: dict[str, list] = {}
            for entry in group.entries:
                entries_of_place.setdefault('' if group.heading else entry.place, []).append(entry)
            for place, entries in entries_of_place.items():
                if place:
                    lines.append(Line(place))
                for entry in entries:
                    note = f' ({entry.note})' if entry.note else ''
                    lines.append(Line(entry.name + note, Style.ENTRY))
                    if entry.text:
                        lines += [*_quoted(entry.text), EMPTY_LINE]
            lines += [Line(text) for text in (group.more, group.advice) if text]
            lines.append(EMPTY_LINE)
        if message.more:
            lines += [Line(message.more), EMPTY_LINE]
        if message.link is not None and self.link('x', message.link.address):
            lines += [Line(message.link.text, Style.LINK, message.link.address), EMPTY_LINE]
        if message.advice:
            lines += [Line(message.advice), EMPTY_LINE]
        if message.technical_text:
            lines += [Line(message.technical_heading), Line(message.technical_text, Style.CODE), EMPTY_LINE]
        if message.log_note:
            lines.append(Line(message.log_note))
        return lines


class PlainTextFormatter(ChatFormatter):
    def escape(self, text: str) -> str:
        return text

    def bold(self, escaped_text: str) -> str:
        return escaped_text

    def link(self, escaped_text: str, address: str) -> str:
        return f'{escaped_text}: {address}'


def _quoted(text: str) -> list[Line]:
    return [Line(line, Style.QUOTE) for line in text.split('\n')]


def _split_line(line: Line, fits: Callable[[Line], bool]) -> tuple[Line, Line]:
    "Cut off as much from the start as fits, between two words if possible."
    shortest, longest = 1, len(line.text)
    while shortest < longest:
        middle = (shortest + longest + 1) // 2
        if fits(replace(line, text=line.text[:middle])):
            shortest = middle
        else:
            longest = middle - 1
    last_space = line.text.rfind(' ', 0, shortest)
    cut = last_space if last_space > shortest // 2 else shortest
    return replace(line, text=line.text[:cut]), replace(line, text=line.text[cut:].lstrip(' '))
