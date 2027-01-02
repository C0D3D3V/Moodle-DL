"""The words of all notifications. No other module of the notifications has any."""

import gettext
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from moodle_dl.failures import (
    NEXT_TRIES,
    REASONS_OF_A_FAILED_COMMAND,
    CommandFailureKind,
    DownloadFailure,
    DownloadFailureKind,
    MovedMoodleError,
    NextTry,
    PostSyncCommandError,
    RunFailureKind,
    classify_failed_run,
    describe_for_a_bug_report,
)
from moodle_dl.language import N_
from moodle_dl.left_out_courses import REASONS_IN_CONFIG, REASONS_OF_THE_WHOLE_LIST, LeftOutCourse, Reason
from moodle_dl.notifications.message import Entry, Group, Link, Message, MessageKind, Room
from moodle_dl.notifications.news import Change, CourseNews, State
from moodle_dl.types import SEPARATOR_OF_SECTIONS
from moodle_dl.version import ISSUES_URL

_COURSE_IN_TITLE = 40
_COURSE_BESIDE_ANOTHER_IN_TITLE = 28
_COURSE_IN_TEXT = 120
_NAME_IN_TITLE = 60
_NAME_IN_LIST = 80
_PLACE_IN_LIST = 80
_SHORTEST_PARENT = 20
_PERSON = 60
_PREVIEW = 140
_ERROR_TEXT = 200
_LONGEST_EXTENSION = 5

# Characters that XML forbids, and those that turn the direction of the text around them
_UNWANTED_CHARACTERS = re.compile(
    '[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff\u202a-\u202e\u2066-\u2069]'
)

_COMMAND_FOR_A_NEW_LOGIN = 'moodle-dl --new-token'
_LOGIN_IS_REFUSED = N_('Moodle no longer accepts your login, so Moodle-DL finds no new files.')
_LOG_IN_AND_CHECK_THE_ADDRESS = N_('Open Moodle-DL, choose "Log in again" and check the address, or run {command}.')
_LOG_IN_AGAIN = N_('Open Moodle-DL and choose "Log in again", or run {command}.')
_LOG_OUT_AND_IN = N_('Log out and in again in the program, or run {command}.')
_MOODLE_WANTS_SOMETHING = N_('Moodle wants something from you first, for example a new password.')
_OPEN_MOODLE = N_('Log in to Moodle in your browser and do what it asks for. Then Moodle-DL works again.')
_OPEN_THE_FILE = N_('Try to open the file on Moodle in your browser. If that does not work either, ask your teacher.')
_TELL_THE_SUPPORT = N_(
    'Tell the support of your university. If you open the file in your browser, do not log in on a page without https.'
)
_ALLOW_THE_SERVER = N_(
    'Moodle-DL can load it all the same, but then others could read the key to your account. The program offers this'
    ' after a download, and the command line has {command}.'
)
_ALLOW_SOME_SERVERS = N_(
    'Moodle-DL can load some of these files all the same, but then others could read the key to your account. The'
    ' program offers this after a download, and the command line has {command}.'
)
_FOUND_NOTHING = N_('Moodle-DL could not look for new files. It tries again next time.')

# In Chinese or Japanese, the text goes on without a space.
_ADDRESS_AT_THE_END = re.compile(r'https?://[!-(*-~]*$')

_REASONS = {
    DownloadFailureKind.TIMEOUT: N_('The server did not answer in time.'),
    DownloadFailureKind.NOT_CONNECTED: N_('Moodle-DL could not connect to the server.'),
    DownloadFailureKind.CERTIFICATE: N_('The certificate of the server is not valid, for example because it expired.'),
    DownloadFailureKind.INTERRUPTED: N_('The connection broke during the download.'),
    DownloadFailureKind.REFUSED: N_('The server refused access (error {status}).'),
    DownloadFailureKind.MISSING: N_('The file is not on the server any more (error {status}).'),
    DownloadFailureKind.TOO_MANY_REQUESTS: N_('The server got too many requests (error {status}).'),
    DownloadFailureKind.SERVER: N_('The server has a problem (error {status}).'),
    DownloadFailureKind.BAD_STATUS: N_('The server answered with an error (error {status}).'),
    DownloadFailureKind.WEB_PAGE: N_('Moodle sent a web page instead of the file, for example a login page.'),
    DownloadFailureKind.VIDEO: N_('The video could not be downloaded.'),
    DownloadFailureKind.NEEDS_BROWSER_LOGIN: N_(
        'The file opens only in a logged in browser, and Moodle-DL has no private token.'
    ),
    DownloadFailureKind.ONCE_ONLY: N_(
        'The activity could not be downloaded. Moodle-DL opens it only once, because teachers see each view.'
    ),
    DownloadFailureKind.PARTLY: N_(
        'Not all videos of the activity could be downloaded. Moodle-DL opens it only once, because teachers see each'
        ' view.'
    ),
    DownloadFailureKind.DISK_FULL: N_('There is no space left on the disk.'),
    DownloadFailureKind.NOT_WRITABLE: N_('Moodle-DL may not write to the folder.'),
    DownloadFailureKind.FILE_IN_USE: N_('The file is open in another program.'),
    DownloadFailureKind.LOGIN: _LOGIN_IS_REFUSED,
    DownloadFailureKind.BROWSER: _MOODLE_WANTS_SOMETHING,
    DownloadFailureKind.MAINTENANCE: N_('Moodle is under maintenance.'),
    DownloadFailureKind.ELSEWHERE: N_('The file leads to another server. Nothing was sent there.'),
    DownloadFailureKind.UNENCRYPTED: N_(
        'The file is at a server without encryption. Others in the same network could read your login, so nothing was'
        ' sent there.'
    ),
    DownloadFailureKind.OTHER: N_('The reason is not known.'),
}

# What to do, and the command in it
_ADVICE = {
    DownloadFailureKind.REFUSED: (_OPEN_THE_FILE, ''),
    DownloadFailureKind.BAD_STATUS: (_OPEN_THE_FILE, ''),
    DownloadFailureKind.WEB_PAGE: (_OPEN_THE_FILE, ''),
    DownloadFailureKind.ELSEWHERE: (_OPEN_THE_FILE, ''),
    DownloadFailureKind.UNENCRYPTED: (_TELL_THE_SUPPORT, ''),
    DownloadFailureKind.VIDEO: (
        N_('If it never works, run {command} once. Then Moodle-DL stops trying.'),
        'moodle-dl --ignore-ytdl-errors',
    ),
    DownloadFailureKind.NEEDS_BROWSER_LOGIN: (_LOG_OUT_AND_IN, _COMMAND_FOR_A_NEW_LOGIN),
    DownloadFailureKind.ONCE_ONLY: (
        N_('To try again, choose it in the program under Missing files or run {command}.'),
        'moodle-dl --manage-database',
    ),
    DownloadFailureKind.PARTLY: (
        N_(
            'To try again, first move the videos that you have to another folder. Then choose the activity in the'
            ' program under Missing files or run {command}.'
        ),
        'moodle-dl --manage-database',
    ),
    DownloadFailureKind.DISK_FULL: (N_('Free up space, then start Moodle-DL again.'), ''),
    DownloadFailureKind.NOT_WRITABLE: (N_('Check the rights of the download folder.'), ''),
    DownloadFailureKind.FILE_IN_USE: (N_('Close it in the other program.'), ''),
    DownloadFailureKind.LOGIN: (_LOG_IN_AGAIN, _COMMAND_FOR_A_NEW_LOGIN),
    DownloadFailureKind.BROWSER: (_OPEN_MOODLE, ''),
}

# Title, what happened, what to do
_RUN_FAILURES = {
    RunFailureKind.LOGIN: (N_('Moodle-DL needs you to log in again'), _LOGIN_IS_REFUSED, _LOG_IN_AGAIN),
    RunFailureKind.LOGGED_OUT: (
        N_('Moodle-DL is logged out'),
        N_('Nobody is logged in any more, so Moodle-DL finds no new files. Your files stay.'),
        N_('Open Moodle-DL and log in, or run {command}.'),
    ),
    RunFailureKind.MOVED: (
        N_('Your Moodle has probably moved'),
        N_(
            'Your Moodle is now probably at {host}. Nothing was sent there, so Moodle-DL finds no new files.'
            ' Your files stay.'
        ),
        _LOG_IN_AND_CHECK_THE_ADDRESS,
    ),
    RunFailureKind.MOVED_FOR_NOW: (
        N_('Moodle is redirecting to another address at the moment'),
        N_(
            'Your Moodle is redirecting to {host} at the moment. Nothing was sent there, so Moodle-DL finds no new'
            ' files.'
        ),
        N_(
            'Moodle-DL tries again next time. If it stays like that, open Moodle-DL, choose "Log in again" and check'
            ' the address, or run {command}.'
        ),
    ),
    RunFailureKind.UNENCRYPTED: (
        N_('Moodle wants to go on without encryption'),
        N_('Others in the same network could read your login. Nothing was sent, so Moodle-DL finds no new files.'),
        _LOG_IN_AND_CHECK_THE_ADDRESS,
    ),
    RunFailureKind.BROWSER: (N_('Moodle is waiting for you in the browser'), _MOODLE_WANTS_SOMETHING, _OPEN_MOODLE),
    RunFailureKind.CONNECTION: (
        N_('Moodle cannot be reached'),
        _FOUND_NOTHING,
        N_(
            'If Moodle does not open in your browser either, just wait. Otherwise check the internet connection of the'
            ' computer that runs Moodle-DL.'
        ),
    ),
    RunFailureKind.MOODLE_PROBLEM: (
        N_('Moodle has a problem at the moment'),
        _FOUND_NOTHING,
        N_('You do not have to do anything.'),
    ),
    RunFailureKind.CERTIFICATE: (
        N_('The certificate of Moodle is not valid'),
        _FOUND_NOTHING,
        N_(
            'If your browser warns you about Moodle too, just wait. Otherwise check the date and the time of the'
            ' computer that runs Moodle-DL.'
        ),
    ),
    RunFailureKind.MAINTENANCE: (
        N_('Moodle is under maintenance'),
        _FOUND_NOTHING,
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
    RunFailureKind.NOT_WRITABLE: (
        N_('Moodle-DL may not save anything'),
        N_('Moodle-DL may not write to its files, so it stopped.'),
        N_('Check the rights of the folder {folder} and of the files in it.'),
    ),
    RunFailureKind.DATABASE: (
        N_('Moodle-DL can not read its database'),
        N_('Your files are not changed. Moodle-DL tries again next time.'),
        N_('If this keeps happening, restart the computer that runs Moodle-DL.'),
    ),
    RunFailureKind.CHOICE_OF_COURSES: (
        N_('Moodle-DL can not read your choice of courses'),
        N_('Nothing was downloaded. The files you already have stay as they are.'),
        N_('Choose your courses again on the page Courses, or run moodle-dl --config.'),
    ),
    RunFailureKind.SETTING: (
        N_('Moodle-DL can not read a setting'),
        N_('Nothing was downloaded. The files you already have stay as they are.'),
        N_(
            'Open Moodle-DL and scan. It names the setting and leads you there. Or correct config.json, the text below'
            ' says where.'
        ),
    ),
    RunFailureKind.COMMAND: (
        N_('The command after the download failed'),
        N_('Your files are saved, but the command {name} did not work. {reason}'),
        N_(
            'Check the script, or the command in config.json (post_sync_command). It runs again after the next'
            ' download.'
        ),
    ),
    RunFailureKind.UNEXPECTED: (
        N_('Moodle-DL stopped unexpectedly'),
        N_('The files you already have stay as they are. Moodle-DL tries again next time.'),
        N_('If this keeps happening, report it at {url} with the text below. Remove private data first.'),
    ),
}
_WRONG_ENTRY_OF_THE_COMMAND = (
    N_('The command after the download failed'),
    N_(
        'Your files are saved, but no command ran: the entry post_sync_command in config.json is not written correctly.'
    ),
    N_('Correct the entry.'),
)
_WITH_TECHNICAL_TEXT = (
    RunFailureKind.CONNECTION,
    RunFailureKind.MOODLE_PROBLEM,
    RunFailureKind.CERTIFICATE,
    RunFailureKind.APP_ACCESS,
    RunFailureKind.NOT_WRITABLE,
    RunFailureKind.DATABASE,
    RunFailureKind.CHOICE_OF_COURSES,
    RunFailureKind.SETTING,
    RunFailureKind.UNEXPECTED,
)


@dataclass(frozen=True)
class FailedFile:
    name: str
    course: str
    failure: DownloadFailure
    # Files that failed for the same reason and are not listed one by one
    other_files: int = 0


class MessageBuilder:
    def __init__(self, translations: gettext.NullTranslations):
        self._gettext = translations.gettext
        self._ngettext = translations.ngettext
        self._pgettext = translations.pgettext

    def _create_message(self, kind: MessageKind, title: str, preview: str, **parts: Any) -> Message:
        return Message(
            kind,
            title,
            one_line(preview, _PREVIEW),
            kind_name={
                MessageKind.CHANGES: self._gettext('News from your courses'),
                MessageKind.PROBLEM: self._gettext('Problem report'),
                MessageKind.TEST: self._pgettext('kind of a mail', 'Test'),
            }[kind],
            heading_of_advice=self._gettext('What you can do'),
            last_line=self._gettext(
                'Sent by Moodle-DL on your computer. Moodle-DL is an independent project and not part of Moodle.'
            ),
            **parts,
        )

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

        shown_courses, hidden_courses = _first_ones(news, room.groups)
        is_one_course = len(news) == 1
        return self._create_message(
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
        full_text = _clean(change.text)
        text = _cut_text(full_text, room.text_length)
        place = _shorten_place(change.section)
        if change.author:
            place = self._gettext('{author} in {forum}').format(
                author=one_line(change.author, _PERSON), forum=one_line(change.forum, _PLACE_IN_LIST)
            )
        # The addresses of links are in the text.
        files = [other for other in attached if not other.is_link or room.entries_in_few_courses is None]
        shown, hidden = _first_ones(files, room.entries_in_few_courses)
        paragraph = ', '.join(part for part in (place, self._note_beside_state(change)) if part)
        link = self._link_to_course(course)
        if change.post_address and change.state != State.DELETED:
            link = Link(self._gettext('Open the post on Moodle'), change.post_address)
        return self._create_message(
            MessageKind.CHANGES,
            self._title_of_single_change(course, change),
            text or paragraph,
            paragraphs=[paragraph] if paragraph else [],
            text=text,
            text_note=self._gettext('The text goes on in the file {name}.').format(name=one_line(change.file_name))
            if text != full_text or change.is_text_cut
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
                State.RENAMED: self._gettext('Renamed in {course}: {name}'),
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
            State.RENAMED: self._ngettext('{n} renamed', '{n} renamed', count),
            State.DELETED: self._ngettext('{n} deleted', '{n} deleted', count),
        }[state].format(n=count)

    def _preview_of_changes(self, news: list[CourseNews], changes: list[Change]) -> str:
        if len(news) > 2:
            names = [self._course_with_count(course) for course in news]
        else:
            names = [_file_name(change.name, _NAME_IN_LIST) for change in changes]
        return ', '.join(names)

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
        place = _shorten_place(change.section)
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
                State.RENAMED: self._pgettext('state of a file', 'Renamed'),
                State.DELETED: self._pgettext('state of a file', 'Deleted on Moodle'),
            }[change.state],
            text=_clean(change.text) + (' ...' if change.is_text_cut else '') if room.text_length is None else '',
        )

    def _note_of(self, change: Change) -> str:
        if change.state == State.CHANGED:
            return self._gettext('changed')
        if change.state == State.DELETED:
            return self._gettext('deleted on Moodle')
        if change.state == State.RENAMED:
            return self._gettext('renamed, was {name}').format(name=_file_name(change.old_name, _NAME_IN_LIST))
        if change.old_place:
            return self._gettext('moved, was in {place}').format(place=_shorten_place(change.old_place))
        return ''

    def _note_beside_state(self, change: Change) -> str:
        "Where the state stands beside it"
        if change.old_name:
            return self._gettext('was {name}').format(name=_file_name(change.old_name, _NAME_IN_LIST))
        if change.old_place:
            return self._gettext('was in {place}').format(place=_shorten_place(change.old_place))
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

        retry = self._gettext('Moodle-DL tries again next time.')
        retry_for_all = retry_for_some = ''
        next_tries = {NEXT_TRIES[file.failure.kind] for file in files}
        if next_tries == {NextTry.CAN_WORK_BY_ITSELF}:
            retry_for_all = self._gettext('Moodle-DL tries again next time. You do not have to do anything.')
        elif NextTry.NEEDS_THE_USER not in next_tries:
            retry_for_all = retry
        else:
            retry_for_some = retry

        reasons = list(by_reason.items())
        shown, _hidden = _first_ones(reasons, room.groups)
        hidden_files = sum(1 + file.other_files for _reason, group in reasons[len(shown) :] for file in group)
        return self._create_message(
            MessageKind.PROBLEM,
            title,
            f'{shown[0][0]} {retry_for_all}',
            paragraphs=[retry_for_all] if retry_for_all else [],
            groups=[self._group_of_reason(reason, group, room, retry_for_some) for reason, group in shown],
            more=self._more(hidden_files),
        )

    def _reason_of(self, file: FailedFile) -> str:
        return self._gettext(_REASONS[file.failure.kind]).format(status=one_line(file.failure.code, _NAME_IN_LIST))

    def _group_of_reason(self, reason: str, files: list[FailedFile], room: Room, retry: str) -> Group:
        shown, hidden = _first_ones(files, room.files_per_problem)
        kind = files[0].failure.kind
        advice, command = _ADVICE.get(kind, ('', ''))
        advice = self._gettext(advice).format(command=command) if advice else ''
        helped_by_a_permission = [bool(file.failure.server_to_allow) for file in files]
        if any(helped_by_a_permission):
            way = _ALLOW_THE_SERVER if all(helped_by_a_permission) else _ALLOW_SOME_SERVERS
            advice += ' ' + self._gettext(way).format(command='--send-token-unencrypted-to')
        if NEXT_TRIES[kind] is not NextTry.NEEDS_THE_USER:
            advice = f'{retry} {advice}'.strip()
        return Group(
            heading=reason,
            entries=[
                Entry(
                    self._gettext('{name} ({course})').format(
                        name=_file_name(file.name, _NAME_IN_LIST), course=one_line(file.course, _COURSE_IN_TITLE)
                    ),
                    technical_text=one_line(file.failure.technical_text, _ERROR_TEXT),
                )
                for file in shown
            ],
            more=self._more(hidden + sum(file.other_files for file in files)),
            advice=advice,
        )

    def build_left_out_courses(self, courses: list[LeftOutCourse], room: Room) -> Message:
        "@param courses: At least one"
        unreadable = [course for course in courses if course.reason is Reason.UNREADABLE_OPTIONS]
        lasting = [course for course in courses if course.reason is Reason.SERVER_FAILS]
        others = [course for course in courses if course.reason not in (*REASONS_IN_CONFIG, Reason.SERVER_FAILS)]
        own = [course for course in others if course.is_own]
        groups = [self._group_of_unreadable_options(unreadable, room)] if unreadable else []
        if any(course.reason is Reason.LIST_UNREADABLE for course in courses):
            groups.append(
                Group(
                    heading=self._gettext(
                        'Moodle-DL can not read in config.json which public courses you have chosen.'
                    ),
                    advice=self._gettext('Add them again in Moodle-DL under Courses.'),
                )
            )
        if own:
            groups.append(self._group_of_own_courses(own, room))
        for reason in Reason:
            public = [course for course in others if course.reason is reason and not course.is_own]
            if public:
                groups.append(self._group_of_public_courses(reason, public, room))
        removable = [course for course in others if not course.is_own and course.reason is not Reason.LIST_REFUSED]
        if removable:
            # LIST_REFUSED never comes together with another reason of a public course.
            groups[-1] = replace(groups[-1], advice=self._explain_how_to_remove(removable))
        if lasting:
            groups.append(self._group_of_courses_with_a_lasting_fault(lasting, room))
        if others or lasting:
            promise = self._gettext('Your files stay. Moodle-DL tries again each time, and tells you only once.')
        else:
            promise = self._gettext('Your files stay. Moodle-DL tells you this only once.')
        return self._create_message(
            MessageKind.PROBLEM,
            self._title_of_left_out_courses(courses, sum(course.is_own for course in courses)),
            f'{groups[0].heading} {promise}',
            groups=groups,
            more=promise,
        )

    def _title_of_left_out_courses(self, courses: list[LeftOutCourse], number_of_own: int) -> str:
        count = len(courses)
        if any(course.reason in REASONS_OF_THE_WHOLE_LIST for course in courses):
            if number_of_own:
                return self._gettext('Courses left out')
            return self._gettext('Your public courses are left out')
        if count == 1:
            title = (
                self._gettext('Course left out: {name}')
                if number_of_own
                else self._gettext('Public course left out: {name}')
            )
            return title.format(name=self._name_of_left_out_course(courses[0], _COURSE_IN_TITLE))
        if number_of_own:
            return self._ngettext('{n} course left out', '{n} courses left out', count).format(n=count)
        return self._ngettext('{n} public course left out', '{n} public courses left out', count).format(n=count)

    def _name_of_left_out_course(self, course: LeftOutCourse, max_length: int) -> str:
        return one_line(course.name, max_length) or self._gettext('course {id}').format(id=course.course_id)

    def _group_of_unreadable_options(self, courses: list[LeftOutCourse], room: Room) -> Group:
        advice = self._gettext('Open Moodle-DL and scan. It leads you to the options.')
        if all(course.is_own for course in courses):
            # The wizard does not ask about public courses.
            advice += ' ' + self._gettext('Or run {command}.').format(command='moodle-dl --config')
        return self._group_of_left_out_courses(
            self._ngettext(
                'Moodle-DL can not read some options of this course in config.json.',
                'Moodle-DL can not read some options of these courses in config.json.',
                len(courses),
            ),
            courses,
            room,
            advice=advice,
        )

    def _group_of_own_courses(self, courses: list[LeftOutCourse], room: Room) -> Group:
        count = len(courses)
        return self._group_of_left_out_courses(
            self._ngettext(
                'Moodle does not give the content of your course.',
                'Moodle does not give the content of these courses of yours.',
                count,
            ),
            courses,
            room,
            advice=self._ngettext(
                'If it stays like that, open it in your browser and tell the support of your university.',
                'If it stays like that, open them in your browser and tell the support of your university.',
                count,
            ),
        )

    def _group_of_courses_with_a_lasting_fault(self, courses: list[LeftOutCourse], room: Room) -> Group:
        count = len(courses)
        return self._group_of_left_out_courses(
            self._ngettext(
                'Moodle has had a problem with this course for more than a day.',
                'Moodle has had a problem with these courses for more than a day.',
                count,
            ),
            courses,
            room,
            advice=self._ngettext(
                'Open it in your browser and tell the support of your university.',
                'Open them in your browser and tell the support of your university.',
                count,
            ),
        )

    def _group_of_public_courses(self, reason: Reason, courses: list[LeftOutCourse], room: Room) -> Group:
        count = len(courses)
        if reason is Reason.LIST_REFUSED:
            return Group(heading=self._gettext('Moodle does not answer the question about public courses.'))
        if reason is Reason.NOT_SHOWN:
            heading = self._ngettext(
                'Moodle does not show it. It is gone, or you may not see it.',
                'Moodle does not show them. They are gone, or you may not see them.',
                count,
            )
        elif reason is Reason.NO_ACCESS:
            heading = self._ngettext(
                'Moodle does not let you see its content.', 'Moodle does not let you see their content.', count
            )
        else:
            heading = self._ngettext('Moodle does not give its content.', 'Moodle does not give their content.', count)
        return self._group_of_left_out_courses(heading, courses, room)

    def _explain_how_to_remove(self, courses: list[LeftOutCourse]) -> str:
        number = courses[0].course_id if len(courses) == 1 else 'NUMBER'
        return self._ngettext(
            'If you do not want it any more, remove it in Moodle-DL under Courses, or run {command}.',
            'If you do not want them any more, remove them in Moodle-DL under Courses, or run {command}.',
            len(courses),
        ).format(command=f'moodle-dl --remove-public-course {number}')

    def _group_of_left_out_courses(
        self, heading: str, courses: list[LeftOutCourse], room: Room, advice: str = ''
    ) -> Group:
        shown, hidden = _first_ones(courses, room.files_per_problem)
        return Group(
            heading=heading,
            entries=[
                Entry(
                    self._gettext('{name} (ID {id})').format(
                        name=one_line(course.name, _NAME_IN_LIST), id=course.course_id
                    )
                    if course.name
                    else self._gettext('ID {id}').format(id=course.course_id),
                    technical_text=', '.join(course.unreadable_options),
                )
                for course in shown
            ],
            more=self._more(hidden),
            advice=advice,
        )

    def build_error(self, error: BaseException, folder: str, log_path: str = '') -> Message:
        "@param log_path: Empty if this run writes no log file"
        kind = classify_failed_run(error)
        values = {
            'folder': one_line(folder),
            'command': _COMMAND_FOR_A_NEW_LOGIN,
            'url': ISSUES_URL,
            'host': error.host if isinstance(error, MovedMoodleError) else '',
        }
        parts = _RUN_FAILURES[kind]
        if isinstance(error, PostSyncCommandError):
            if error.kind is CommandFailureKind.WRONG_ENTRY:
                parts = _WRONG_ENTRY_OF_THE_COMMAND
            else:
                reason = self._gettext(REASONS_OF_A_FAILED_COMMAND[error.kind]).format(status=error.exit_status)
                values |= {'name': error.name, 'reason': reason}
        title, text, advice = (self._gettext(part).format(**values) for part in parts)
        has_technical_text = kind in _WITH_TECHNICAL_TEXT
        return self._create_message(
            MessageKind.PROBLEM,
            title,
            text,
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
        return self._create_message(
            MessageKind.TEST, self._gettext('Test message from Moodle-DL'), text, paragraphs=[text]
        )


def one_line(text: str, max_length: int | None = None) -> str:
    text = ' '.join(_clean(text).split())
    if max_length is None or len(text) <= max_length:
        return text
    return _cut_between_emoji(text, max_length - 3).rstrip(' ,') + '...'


def _shorten_place(place: str) -> str:
    "The name of a subsection is cut last. Otherwise all those of a section with a long name would look the same."
    place = one_line(place)
    parent, separator, name = place.rpartition(SEPARATOR_OF_SECTIONS)
    if len(place) <= _PLACE_IN_LIST or not parent:
        return one_line(place, _PLACE_IN_LIST)
    name = one_line(name, _PLACE_IN_LIST - _SHORTEST_PARENT - len(separator))
    return one_line(parent, _PLACE_IN_LIST - len(separator) - len(name)) + separator + name


def _cut_between_emoji(text: str, length: int) -> str:
    "One emoji can consist of several characters, joined by U+200D."
    start = text[:length] + ('\u200d' if text.startswith('\u200d', length) else '')
    return re.sub('(?:[^\u200d]\u200d)+$', '', start)


def _clean(text: str) -> str:
    return _UNWANTED_CHARACTERS.sub('', text)


def _file_name(name: str, max_length: int) -> str:
    "A name that is cut keeps its extension."
    name = one_line(name)
    stem, dot, extension = name.rpartition('.')
    if len(name) <= max_length or not dot or len(extension) > _LONGEST_EXTENSION:
        return one_line(name, max_length)
    return _cut_between_emoji(stem, max_length - 3 - len(extension)) + '...' + extension


def _find_only_news(changes: list[Change]) -> Change | None:
    "A single change, or the only one with a text if everything else hangs on it."
    if len(changes) == 1:
        return changes[0]
    main_changes = (
        change
        for change in changes
        if change.has_text and all(other is change or other.hangs_on(change) for other in changes)
    )
    return next(main_changes, None)


def _cut_text(text: str, max_length: int | None) -> str:
    if max_length is None or len(text) <= max_length:
        return text
    start = text[:max_length]
    # Half an address leads nowhere.
    if not text[max_length].isspace() and (address := _ADDRESS_AT_THE_END.search(start)):
        before = start[: address.start()].rstrip(' ,.\n(')
        if before:
            return f'{before} ...'
    last_space = max(start.rfind(' '), start.rfind('\n'))
    return (start[:last_space] if last_space > max_length // 2 else start).rstrip(' ,.\n') + ' ...'


def _first_ones(items: Sequence[Any], max_count: int | None) -> tuple[Sequence[Any], int]:
    "@return: The items to show, and how many are left out. That is never one, because its name needs as much room."
    if max_count is None or len(items) <= max_count + 1:
        return items, 0
    return items[:max_count], len(items) - max_count
