"""What is new in the courses, without any words of a message."""

import logging
import os
import re
from dataclasses import dataclass
from enum import Enum, auto
from urllib.parse import urlsplit

from moodle_dl.config import ConfigHelper
from moodle_dl.notifications.readable_text import html_to_text, markdown_to_text
from moodle_dl.types import Course, File

# The names that the forum downloader gives to the text and to the folder of a post
_NAME_OF_POST = re.compile(r'\[\d+\] (?P<author>.+?)(?: response to \[\d+\])?')
_FOLDER_OF_POST = re.compile(r'\d\d-\d\d-\d\d (?P<subject>.+)')


class State(Enum):
    NEW = auto()
    CHANGED = auto()
    MOVED = auto()
    DELETED = auto()


@dataclass(frozen=True)
class Change:
    state: State
    # The subject of a forum post, the name of everything else
    name: str
    section: str
    # Only for a moved file, and only what is different now
    old_name: str = ''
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
    # The same for a post or page and for everything that hangs on it: pictures, attachments and links
    origin: tuple = ()

    @property
    def is_post_or_page(self) -> bool:
        return self.has_text and (bool(self.author) or self.is_html)

    @property
    def file_name(self) -> str:
        return os.path.basename(self.path)

    def load_text(self) -> str:
        "The text of a post, a description or a page. Empty if there is none or it can not be read."
        if not self.has_text:
            return ''
        try:
            with open(self.path, encoding='utf-8', errors='replace') as text_file:
                content = text_file.read()
            return html_to_text(content) if self.is_html else markdown_to_text(content)
        except Exception as error:
            # The converter gets the HTML of a server. The message goes on without the text.
            logging.warning('The text of %r is not in the notification: %s', self.path, error)
            return ''


@dataclass(frozen=True)
class CourseNews:
    name: str
    # Empty if the address of the Moodle is not known
    address: str
    changes: list[Change]


def collect_news(courses: list[Course], config: ConfigHelper) -> list[CourseNews]:
    "@return: Courses with changes, those with the most changes first"
    try:
        url_base = _without_login(config.get_moodle_URL().url_base)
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
    has_text = state in (State.NEW, State.CHANGED) and (
        file.content_type == 'description' or (file.content_type == 'html' and file.module_modname == 'page')
    )
    name = file.content_filename or file.module_name
    post = _describe_post(file) if file.module_modname == 'forum' and file.content_type == 'description' else {}
    moved = _describe_move(stored_file, file) if state == State.MOVED else {}
    return Change(
        **{'name': name, **post, **moved},
        state=state,
        section=file.section_name or '',
        path=file.saved_to or '',
        has_text=has_text,
        is_html=file.content_type == 'html',
        is_link=file.content_type == 'description-url',
        origin=(file.module_id, file.content_filepath),
    )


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
        'post_address': _without_login(file.content_fileurl or ''),
    }


def _describe_move(old_file: File, file: File) -> dict[str, str]:
    if old_file.section_name != file.section_name:
        return {'old_place': old_file.section_name or ''}
    if old_file.content_filename != file.content_filename:
        return {'old_name': old_file.content_filename or ''}
    return {'old_place': os.path.basename(os.path.dirname(old_file.saved_to or ''))}


def _without_login(address: str) -> str:
    "@return: The address without the user name and password it can contain. Empty if it is no address of a web page."
    try:
        parts = urlsplit(address)
    except ValueError:
        return ''
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        return ''
    return parts._replace(netloc=parts.netloc.rpartition('@')[2]).geturl()
