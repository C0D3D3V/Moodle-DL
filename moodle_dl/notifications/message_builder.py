"""The words of all notifications. No other module of the notifications has any."""

import gettext
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from moodle_dl.failures import (
    DownloadFailure,
    DownloadFailureKind,
    RunFailureKind,
    classify_failed_run,
    describe_for_a_bug_report,
)
from moodle_dl.language import N_
from moodle_dl.notifications.message import Entry, Group, Link, Message, MessageKind, Room
from moodle_dl.notifications.news import Change, CourseNews, State

BUG_TRACKER = 'https://github.com/C0D3D3V/Moodle-DL/issues'

_COURSE_IN_TITLE = 40
_COURSE_BESIDE_ANOTHER_IN_TITLE = 28
_COURSE_IN_TEXT = 120
_NAME_IN_TITLE = 60
_NAME_IN_LIST = 80
_PLACE_IN_LIST = 80
_PERSON = 60
_PREVIEW = 140
_ERROR_TEXT = 200
_LONGEST_EXTENSION = 5

# Characters that XML forbids, and those that turn the direction of the text around them
_UNWANTED_CHARACTERS = re.compile(
    '[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff\u202a-\u202e\u2066-\u2069]'
)

_REASONS = {
    DownloadFailureKind.TIMEOUT: N_('The server did not answer in time.'),
    DownloadFailureKind.INTERRUPTED: N_('The connection broke during the download.'),
    DownloadFailureKind.REFUSED: N_('The server refused access (error {status}).'),
    DownloadFailureKind.MISSING: N_('The file is not on the server any more (error 404).'),
    DownloadFailureKind.SERVER: N_('The server has a problem (error {status}).'),
    DownloadFailureKind.WEB_PAGE: N_('Moodle sent a web page instead of the file, for example a login page.'),
    DownloadFailureKind.VIDEO: N_('The video could not be downloaded.'),
    DownloadFailureKind.NEEDS_BROWSER_LOGIN: N_(
        'The file opens only in a logged in browser, and Moodle-DL has no private token.'
    ),
    DownloadFailureKind.ONCE_ONLY: N_('Moodle-DL opens this activity only once, because teachers see each view.'),
    DownloadFailureKind.DISK_FULL: N_('There is no space left on the disk.'),
    DownloadFailureKind.NOT_WRITABLE: N_('Moodle-DL may not write to the folder.'),
    DownloadFailureKind.LOGIN: N_('Moodle no longer accepts your login, so Moodle-DL finds no new files.'),
    DownloadFailureKind.BROWSER: N_('Moodle wants something from you first, for example a new password.'),
    DownloadFailureKind.MAINTENANCE: N_('Moodle is under maintenance'),
    DownloadFailureKind.OTHER: N_('Unknown reason: {error}'),
}

# What to do, and the command in it
_ADVICE = {
    DownloadFailureKind.REFUSED: (
        N_('Try to open the file on Moodle in your browser. If that does not work either, ask your teacher.'),
        '',
    ),
    DownloadFailureKind.VIDEO: (
        N_('If it never works, run {command} once. Then Moodle-DL stops trying.'),
        'moodle-dl --ignore-ytdl-errors',
    ),
    DownloadFailureKind.NEEDS_BROWSER_LOGIN: (N_('Log in again: {command}.'), 'moodle-dl --new-token'),
    DownloadFailureKind.ONCE_ONLY: (
        N_('To try again, choose it in the program under Missing files or run {command}.'),
        'moodle-dl --manage-database',
    ),
    DownloadFailureKind.DISK_FULL: (N_('Free up space, then start Moodle-DL again.'), ''),
    DownloadFailureKind.NOT_WRITABLE: (N_('Check the rights of the download folder.'), ''),
    DownloadFailureKind.LOGIN: (
        N_('Log out and in again in the program, or run {command}.'),
        'moodle-dl --new-token',
    ),
    DownloadFailureKind.BROWSER: (
        N_('Log in to Moodle in your browser and do what it asks for. Then Moodle-DL works again.'),
        '',
    ),
}

# Title, what happened, what to do
_RUN_FAILURES = {
    RunFailureKind.LOGIN: (
        N_('Moodle-DL needs you to log in again'),
        N_('Moodle no longer accepts your login, so Moodle-DL finds no new files.'),
        N_('Log out and in again in the program, or run {command}.'),
    ),
    RunFailureKind.BROWSER: (
        N_('Moodle is waiting for you in the browser'),
        N_('Moodle wants something from you first, for example a new password.'),
        N_('Log in to Moodle in your browser and do what it asks for. Then Moodle-DL works again.'),
    ),
    RunFailureKind.CONNECTION: (
        N_('Moodle cannot be reached'),
        N_('Moodle-DL could not look for new files. It tries again next time.'),
        N_(
            'If Moodle does not open in your browser either, just wait. Otherwise check the internet connection of the'
            ' computer that runs Moodle-DL.'
        ),
    ),
    RunFailureKind.MAINTENANCE: (
        N_('Moodle is under maintenance'),
        N_('Moodle-DL could not look for new files. It tries again next time.'),
        N_('You do not have to do anything.'),
    ),
    RunFailureKind.APP_ACCESS: (
        N_('Moodle does not let Moodle-DL in'),
        N_('Your Moodle does not answer programs like the Moodle app at the moment.'),
        N_('If this stays, ask the support of your university whether the Moodle app is allowed.'),
    ),
    RunFailureKind.DISK_FULL: (
        N_('No space left for Moodle-DL'),
        N_('The disk with the folder {folder} is full. Moodle-DL stopped.'),
        N_('Free up space, then start Moodle-DL again. It continues where it stopped.'),
    ),
    RunFailureKind.UNEXPECTED: (
        N_('Moodle-DL stopped unexpectedly'),
        N_('The files you already have stay as they are. Moodle-DL tries again next time.'),
        N_('If this keeps happening, report it at {url} with the text below. Remove private data first.'),
    ),
}
_WITH_TECHNICAL_TEXT = (RunFailureKind.APP_ACCESS, RunFailureKind.UNEXPECTED)


@dataclass(frozen=True)
class FailedFile:
    name: str
    course: str
    failure: DownloadFailure
    error_text: str
    # Files that failed for the same reason and are not listed one by one
    other_files: int = 0


class MessageBuilder:
    def __init__(self, translations: gettext.NullTranslations):
        self._gettext = translations.gettext
        self._ngettext = translations.ngettext
        self._pgettext = translations.pgettext

    # ---------------------------- Changes ------------------------------------

    def build_changes(self, news: list[CourseNews], room: Room) -> Message:
        "@param news: At least one course, each with at least one change"
        changes = [change for course in news for change in course.changes]
        hint = ''
        if any(change.state == State.DELETED for change in changes):
            hint = self._gettext('Moodle-DL does not delete your copies of deleted files.')
        only_change = _find_only_news(changes)
        if only_change is not None:
            attached = [change for change in changes if change is not only_change]
            return self._build_single_change(news[0], only_change, attached, room, hint)

        shown_courses, hidden_courses = _first_ones(news, room.courses)
        is_one_course = len(news) == 1
        return Message(
            MessageKind.CHANGES,
            self._title_of_changes(news, changes),
            self._preview_of_changes(news, changes),
            groups=[self._group_of_course(course, len(news), room) for course in shown_courses],
            more=self._ngettext('and {n} more course', 'and {n} more courses', hidden_courses).format(n=hidden_courses)
            if hidden_courses
            else '',
            link=self._link_to_course(news[0]) if is_one_course else None,
            hint=hint,
        )

    def _build_single_change(
        self, course: CourseNews, change: Change, attached: list[Change], room: Room, hint: str
    ) -> Message:
        full_text = _clean(change.load_text())
        text = _cut_text(full_text, room.text_length)
        place = one_line(change.section, _PLACE_IN_LIST)
        if change.author:
            place = self._gettext('{author} in {forum}').format(
                author=one_line(change.author, _PERSON), forum=one_line(change.forum, _PLACE_IN_LIST)
            )
        # The addresses of links are in the text.
        files = [other for other in attached if not other.is_link or room.entries_in_few_courses is None]
        shown, hidden = _first_ones(files, room.entries_in_few_courses)
        paragraph = ', '.join(part for part in (place, self._note_of(change)) if part)
        link = self._link_to_course(course)
        if change.post_address:
            link = Link(self._gettext('Open the post on Moodle'), change.post_address)
        return Message(
            MessageKind.CHANGES,
            self._title_of_single_change(course, change),
            one_line(text or paragraph, _PREVIEW),
            paragraphs=[paragraph] if paragraph else [],
            text=text,
            text_note=self._gettext('The text goes on in the file {name}.').format(name=one_line(change.file_name))
            if text != full_text
            else '',
            groups=[
                Group(
                    entries=[replace(self._entry_of(other, room), place='') for other in shown], more=self._more(hidden)
                )
            ]
            if files
            else [],
            link=link,
            hint=hint,
        )

    def _title_of_single_change(self, course: CourseNews, change: Change) -> str:
        if change.author and change.state == State.NEW:
            title = self._gettext('New post in {course}: {name}')
        else:
            title = {
                State.NEW: self._gettext('New in {course}: {name}'),
                State.CHANGED: self._gettext('Changed in {course}: {name}'),
                State.MOVED: self._gettext('Moved in {course}: {name}'),
                State.DELETED: self._gettext('Deleted in {course}: {name}'),
            }[change.state]
        return title.format(
            course=one_line(course.name, _COURSE_IN_TITLE), name=_file_name(change.name, _NAME_IN_TITLE)
        )

    def _title_of_changes(self, news: list[CourseNews], changes: list[Change]) -> str:
        summary = self._summary_of(changes)
        if len(news) == 1:
            return self._gettext('{course}: {summary}').format(
                course=one_line(news[0].name, _COURSE_IN_TITLE), summary=summary
            )
        if len(news) == 2:
            first, second = (one_line(course.name, _COURSE_BESIDE_ANOTHER_IN_TITLE) for course in news)
            return self._gettext('{course1}, {course2}: {summary}').format(
                course1=first, course2=second, summary=summary
            )
        return self._ngettext('{summary} in {n} course', '{summary} in {n} courses', len(news)).format(
            summary=summary, n=len(news)
        )

    def _summary_of(self, changes: list[Change]) -> str:
        counts = {state: sum(change.state == state for change in changes) for state in State}
        counts = {state: count for state, count in counts.items() if count}
        total = len(changes)
        if list(counts) == [State.NEW] and not any(change.author or change.has_text for change in changes):
            return self._ngettext('{n} new file', '{n} new files', total).format(n=total)
        if len(counts) > 2:
            return self._ngettext('{n} change', '{n} changes', total).format(n=total)
        return ', '.join(self._count_of_state(state, count) for state, count in counts.items())

    def _count_of_state(self, state: State, count: int) -> str:
        return {
            State.NEW: self._ngettext('{n} new', '{n} new', count),
            State.CHANGED: self._ngettext('{n} changed', '{n} changed', count),
            State.MOVED: self._ngettext('{n} moved', '{n} moved', count),
            State.DELETED: self._ngettext('{n} deleted', '{n} deleted', count),
        }[state].format(n=count)

    def _preview_of_changes(self, news: list[CourseNews], changes: list[Change]) -> str:
        if len(news) > 2:
            names = [self._course_with_count(course) for course in news]
        else:
            names = [_file_name(change.name, _NAME_IN_LIST) for change in changes]
        return one_line(', '.join(names), _PREVIEW)

    def _course_with_count(self, course: CourseNews) -> str:
        return self._gettext('{course} ({n})').format(
            course=one_line(course.name, _COURSE_IN_TEXT), n=len(course.changes)
        )

    def _group_of_course(self, course: CourseNews, count_of_courses: int, room: Room) -> Group:
        if room.counts_many_courses and count_of_courses > 2:
            return Group(heading=self._course_with_count(course))
        limit = room.entries_in_few_courses if count_of_courses <= 3 else room.entries_in_many_courses
        shown, hidden = _first_ones(course.changes, limit)
        return Group(
            heading=one_line(course.name, _COURSE_IN_TEXT) if count_of_courses > 1 else '',
            address=course.address,
            entries=[self._entry_of(change, room) for change in shown],
            more=self._more(hidden),
        )

    def _entry_of(self, change: Change, room: Room) -> Entry:
        name = _file_name(change.name, _NAME_IN_LIST)
        if change.author:
            name = self._gettext('Post "{name}" by {author}').format(name=name, author=one_line(change.author, _PERSON))
        place = one_line(change.section, _PLACE_IN_LIST)
        return Entry(
            name=name,
            note=self._note_of(change),
            place=place,
            place_and_note=', '.join(part for part in (place, self._note_beside_state(change)) if part),
            state=change.state,
            state_name={
                State.NEW: self._pgettext('state of a file', 'New'),
                State.CHANGED: self._pgettext('state of a file', 'Changed'),
                State.MOVED: self._pgettext('state of a file', 'Moved'),
                State.DELETED: self._pgettext('state of a file', 'Deleted on Moodle'),
            }[change.state],
            text=_clean(change.load_text()) if room.text_length is None else '',
        )

    def _note_of(self, change: Change) -> str:
        if change.state == State.CHANGED:
            return self._gettext('changed')
        if change.state == State.DELETED:
            return self._gettext('deleted on Moodle')
        if change.old_name:
            return self._note_beside_state(change)
        if change.state == State.MOVED and change.old_place:
            return self._gettext('moved, was in {place}').format(place=one_line(change.old_place, _PLACE_IN_LIST))
        return ''

    def _note_beside_state(self, change: Change) -> str:
        if change.old_name:
            return self._gettext('renamed, was {name}').format(name=_file_name(change.old_name, _NAME_IN_LIST))
        if change.old_place:
            return self._gettext('was in {place}').format(place=one_line(change.old_place, _PLACE_IN_LIST))
        return ''

    def _link_to_course(self, course: CourseNews) -> Link | None:
        return Link(self._gettext('Open the course on Moodle'), course.address) if course.address else None

    def _more(self, hidden: int) -> str:
        return self._ngettext('and {n} more', 'and {n} more', hidden).format(n=hidden) if hidden else ''

    # ---------------------------- Problems ------------------------------------

    def build_failed_downloads(self, files: list[FailedFile], room: Room) -> Message:
        "@param files: At least one"
        by_reason: dict[str, list[FailedFile]] = {}
        for file in files:
            by_reason.setdefault(self._reason_of(file), []).append(file)
        count = sum(1 + file.other_files for file in files)
        title = self._ngettext('{n} download failed', '{n} downloads failed', count).format(n=count)
        if count == 1:
            title = self._gettext('Download failed: {name}').format(name=_file_name(files[0].name, _NAME_IN_TITLE))

        kinds = {file.failure.kind for file in files}
        retry = self._gettext('Moodle-DL tries again next time. You do not have to do anything.')
        if kinds == {DownloadFailureKind.ONCE_ONLY}:
            retry = ''
        elif kinds & _ADVICE.keys():
            retry = self._gettext('Moodle-DL tries again next time.')

        reasons = list(by_reason.items())
        shown, _hidden = _first_ones(reasons, room.courses)
        hidden_files = sum(1 + file.other_files for _reason, group in reasons[len(shown) :] for file in group)
        return Message(
            MessageKind.PROBLEM,
            title,
            one_line(f'{shown[0][0]} {retry}', _PREVIEW),
            paragraphs=[retry] if retry else [],
            groups=[self._group_of_reason(reason, group, room) for reason, group in shown],
            more=self._more(hidden_files),
        )

    def _reason_of(self, file: FailedFile) -> str:
        return self._gettext(_REASONS[file.failure.kind]).format(
            status=one_line(file.failure.code, _NAME_IN_LIST), error=one_line(file.error_text, _ERROR_TEXT)
        )

    def _group_of_reason(self, reason: str, files: list[FailedFile], room: Room) -> Group:
        shown, hidden = _first_ones(files, room.files_per_problem)
        advice, command = _ADVICE.get(files[0].failure.kind, ('', ''))
        return Group(
            heading=reason,
            entries=[
                Entry(
                    self._gettext('{name} ({course})').format(
                        name=_file_name(file.name, _NAME_IN_LIST), course=one_line(file.course, _COURSE_IN_TITLE)
                    )
                )
                for file in shown
            ],
            more=self._more(hidden + sum(file.other_files for file in files)),
            advice=self._gettext(advice).format(command=command) if advice else '',
        )

    def build_error(self, error: BaseException, folder: str, log_path: str = '') -> Message:
        "@param log_path: Empty if this run writes no log file"
        kind = classify_failed_run(error)
        values = {'folder': one_line(folder), 'command': 'moodle-dl --new-token', 'url': BUG_TRACKER}
        title, text, advice = (self._gettext(part).format(**values) for part in _RUN_FAILURES[kind])
        has_technical_text = kind in _WITH_TECHNICAL_TEXT
        return Message(
            MessageKind.PROBLEM,
            title,
            one_line(text, _PREVIEW),
            paragraphs=[text],
            advice=advice,
            technical_heading=self._gettext('Technical text:') if has_technical_text else '',
            technical_text=_clean(describe_for_a_bug_report(error)) if has_technical_text else '',
            log_note=self._gettext('The log has more details: {path}').format(path=one_line(log_path))
            if log_path
            else '',
        )

    # ---------------------------- Others ------------------------------------

    def build_test(self) -> Message:
        text = self._gettext('It works. You get a message here when Moodle-DL finds something new.')
        return Message(MessageKind.TEST, self._gettext('Test message from Moodle-DL'), text, paragraphs=[text])

    def name_kind_of_mail(self, kind: MessageKind) -> str:
        return {
            MessageKind.CHANGES: self._gettext('News from your courses'),
            MessageKind.PROBLEM: self._gettext('Problem report'),
            MessageKind.TEST: self._pgettext('kind of a mail', 'Test'),
        }[kind]

    def heading_of_advice(self) -> str:
        return self._gettext('What you can do')

    def last_line_of_mail(self) -> str:
        return self._gettext(
            'Sent by Moodle-DL on your computer. Moodle-DL is an independent project and not part of Moodle.'
        )


def one_line(text: str, max_length: int | None = None) -> str:
    text = ' '.join(_clean(text).split())
    if max_length is None or len(text) <= max_length:
        return text
    return text[: max_length - 3].rstrip(' ,') + '...'


def _clean(text: str) -> str:
    return _UNWANTED_CHARACTERS.sub('', text)


def _file_name(name: str, max_length: int) -> str:
    "A name that is cut keeps its extension."
    name = one_line(name)
    stem, dot, extension = name.rpartition('.')
    if len(name) <= max_length or not dot or len(extension) > _LONGEST_EXTENSION:
        return one_line(name, max_length)
    return stem[: max_length - 3 - len(extension)] + '...' + extension


def _find_only_news(changes: list[Change]) -> Change | None:
    "A single change, or the only post or page if everything else hangs on it."
    if len(changes) == 1:
        return changes[0]
    main_changes = [change for change in changes if change.is_post_or_page]
    if len(main_changes) == 1 and all(change.origin == main_changes[0].origin for change in changes):
        return main_changes[0]
    return None


def _cut_text(text: str, max_length: int | None) -> str:
    if max_length is None or len(text) <= max_length:
        return text
    start = text[:max_length]
    last_space = max(start.rfind(' '), start.rfind('\n'))
    return (start[:last_space] if last_space > max_length // 2 else start).rstrip(' ,.\n') + ' ...'


def _first_ones(items: Sequence[Any], max_count: int | None) -> tuple[Sequence[Any], int]:
    "@return: The items to show, and how many are left out. That is never one, because its name needs as much room."
    if max_count is None or len(items) <= max_count + 1:
        return items, 0
    return items[:max_count], len(items) - max_count
