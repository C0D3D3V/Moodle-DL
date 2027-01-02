"""What is new in the courses, without any words of a message."""

import logging
import os
import re
from dataclasses import dataclass
from enum import Enum, auto
from functools import cached_property
from urllib.parse import urlsplit

from moodle_dl.config import ConfigHelper
from moodle_dl.file_naming import NAMING_IN_LISTS
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE
from moodle_dl.names_of_activities import has_own_folder
from moodle_dl.notifications.readable_text import read_text
from moodle_dl.types import Course, File

# The names that the forum downloader gives to the text and to the folder of a post
_NAME_OF_POST = re.compile(r'\[\d+\] (?P<author>.+?)(?: response to \[\d+\])?')
_FOLDER_OF_POST = re.compile(r'\d\d-\d\d-\d\d (?P<subject>.+)')
# No address of Moodle is longer, and a message of a chat would have no room for it.
_LONGEST_ADDRESS = 500


class State(Enum):
    NEW = auto()
    CHANGED = auto()
    MOVED = auto()
    RENAMED = auto()
    DELETED = auto()


@dataclass(frozen=True)
class Change:
    state: State
    # The subject of a forum post, the name of everything else
    name: str
    section: str
    # Only for a renamed file
    old_name: str = ''
    # Only for a moved file
    old_place: str = ''
    # Only for a forum post
    author: str = ''
    forum: str = ''
    post_address: str = ''
    path: str = ''
    has_text: bool = False
    is_html: bool = False
    # Whether it is only an address in a text
    is_link: bool = False
    # Whether it is a link or a picture that the text of a post or description contains
    is_part_of_text: bool = False
    module_id: int = 0
    folder: str = ''

    @property
    def file_name(self) -> str:
        return os.path.basename(self.path)

    def hangs_on(self, other: 'Change') -> bool:
        "Whether it only came because of the text of the other change: its pictures, attachments and links"
        if self.module_id != other.module_id or not other.has_text:
            return False
        # A page can have its pictures in folders.
        return other.is_html or self.is_part_of_text or (bool(other.author) and self.folder == other.folder)

    @property
    def text(self) -> str:
        "The text of a post, a description or a page. Empty if there is none or it can not be read."
        return self._text_and_whether_it_is_cut[0]

    @property
    def is_text_cut(self) -> bool:
        "Whether the text is so long that only its start was read. That start can be empty."
        return self._text_and_whether_it_is_cut[1]

    @cached_property
    def _text_and_whether_it_is_cut(self) -> tuple[str, bool]:
        if not self.has_text:
            return '', False
        try:
            return read_text(self.path, self.is_html)
        except Exception as error:
            # The converter gets the HTML of a server. The message goes on without the text.
            logging.warning('The text of %r is not in the notification: %s', self.path, error)
            return '', False


@dataclass(frozen=True)
class CourseNews:
    name: str
    # Empty if the address of the Moodle is not known
    address: str
    changes: list[Change]


def collect_news(courses: list[Course], config: ConfigHelper) -> list[CourseNews]:
    "@return: Courses with changes, those with the most changes first"
    try:
        url_base = config.get_moodle_URL().url_for_links
    except ValueError:
        url_base = ''
    news = [
        CourseNews(
            config.get_name_of_course(course.id, course.fullname),
            f'{url_base}course/view.php?id={course.id}' if url_base else '',
            [_describe_change(file) for file in course.files],
        )
        for course in courses
        if course.files
    ]
    return sorted(news, key=lambda course: -len(course.changes))


def _describe_change(stored_file: File) -> Change:
    file = stored_file.new_file or stored_file
    state = _state_of(stored_file)
    moved = {}
    if state == State.MOVED:
        state, moved = _describe_move(stored_file, file)
    has_text = state in (State.NEW, State.CHANGED) and (
        file.content_type == 'description' or (file.content_type == 'html' and file.module_modname == 'page')
    )
    post = _describe_post(file) if file.module_modname == 'forum' and file.content_type == 'description' else {}
    return Change(
        **{'name': name_of_file(file), **post, **moved},
        state=state,
        section=file.section_title,
        path=file.saved_to or '',
        has_text=has_text,
        is_html=file.content_type == 'html',
        is_link=file.content_type == 'description-url',
        is_part_of_text=file.content_type in ('description-url', EMBEDDED_FILE_TYPE),
        module_id=file.module_id,
        folder=file.content_filepath or '',
    )


def name_of_file(file: File) -> str:
    return file.content_filename or file.module_name or os.path.basename(file.saved_to or '') or '?'


def _state_of(file: File) -> State:
    if file.modified:
        return State.CHANGED
    if file.moved:
        return State.MOVED
    return State.DELETED if file.deleted else State.NEW


def _describe_post(file: File) -> dict[str, str]:
    name = _NAME_OF_POST.fullmatch(file.content_filename or '')
    folder = _FOLDER_OF_POST.fullmatch((file.content_filepath or '').strip('/'))
    if name is None or folder is None:
        return {}
    return {
        'name': folder['subject'],
        'author': name['author'],
        'forum': file.module_name or '',
        'post_address': _address_for_a_message(file.content_fileurl or ''),
    }


def _describe_move(old_file: File, file: File) -> tuple[State, dict[str, str]]:
    if old_file.section_path != file.section_path:
        is_same_title = old_file.section_title == file.section_title
        return State.MOVED, {} if is_same_title else {'old_place': old_file.section_title}
    is_in_other_folder = os.path.dirname(old_file.saved_to or '') != os.path.dirname(file.saved_to or '')
    if old_file.module_name != file.module_name and has_own_folder(file) and is_in_other_folder:
        return State.MOVED, {'old_place': NAMING_IN_LISTS.to_valid_name(old_file.module_name, is_file=False)}
    if old_file.content_filename != file.content_filename:
        return State.RENAMED, {'old_name': name_of_file(old_file)}
    return State.MOVED, {'old_place': os.path.basename(os.path.dirname(old_file.saved_to or ''))}


def _address_for_a_message(address: str) -> str:
    """
    @return: The address without the user name and password it can contain. Empty if it is no address of a web page or
        too long for a message.
    """
    try:
        parts = urlsplit(address)
    except ValueError:
        return ''
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        return ''
    address = parts._replace(netloc=parts.netloc.rpartition('@')[2]).geturl().replace(' ', '%20')
    return address if len(address) <= _LONGEST_ADDRESS else ''
