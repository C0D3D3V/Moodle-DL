"""
Which discussions of a forum Moodle did not send, and when they are asked for again. Without this note nothing would
find them later: a normal sync reads the list of discussions only down to the newest saved post.
"""

import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from enum import Enum, auto
from http import HTTPStatus

from moodle_dl.moodle.answer_fields import get_whole_number, parse_whole_number
from moodle_dl.moodle.error_answers import (
    CODES_FOR_EVERY_REQUEST,
    CODES_FOR_THE_BROWSER,
    NO_ACCESS_TO_THE_COURSE,
)
from moodle_dl.moodle.forum_discussion import Discussion
from moodle_dl.moodle.known_discussions import MAX_WAIT_SECONDS, get_now
from moodle_dl.moodle.request_helper import (
    BadStatusError,
    BusyMoodleError,
    NoWebServiceError,
    RequestRejectedError,
)
from moodle_dl.moodle.saved_posts import SavedPosts

# One hour less than a day, because a sync that runs once a day can start some minutes earlier than the day before.
SECONDS_BETWEEN_LATER_TRIES = 23 * 60 * 60
MOST_TRIES_PER_SYNC = 10

_CODES_FOR_EVERYTHING = CODES_FOR_EVERY_REQUEST | CODES_FOR_THE_BROWSER | {'dbconnectionfailed'}
# Moodle checks the access to the forum, not to the discussion: validate_context() in external_api.php
_CODES_FOR_THE_FORUM = frozenset({NO_ACCESS_TO_THE_COURSE, 'requireloginerror'})
_CODE_OF_A_FAULT_IN_THE_DATA = 'codingerror'
_OVERLOAD = (HTTPStatus.TOO_MANY_REQUESTS, HTTPStatus.SERVICE_UNAVAILABLE)


class ReachOfFault(Enum):
    "What can not be read if Moodle does not send a discussion"

    DISCUSSION = auto()
    # Either this discussion or everything. Only another request can tell.
    UNCLEAR = auto()
    FORUM = auto()
    EVERYTHING = auto()


def find_reach_of_fault(error: RequestRejectedError | ConnectionError) -> ReachOfFault:
    """
    Moodle sends an unknown code, or none at all, for faults in its data and for faults of its database, its cache or
    its disk. So everything that is not known is unclear.
    """
    if isinstance(error, BusyMoodleError):
        return ReachOfFault.EVERYTHING
    if isinstance(error, RequestRejectedError):
        if error.error_code in _CODES_FOR_EVERYTHING:
            return ReachOfFault.EVERYTHING
        if error.error_code in _CODES_FOR_THE_FORUM:
            return ReachOfFault.FORUM
        if error.error_code == _CODE_OF_A_FAULT_IN_THE_DATA or is_discussion_gone(error):
            return ReachOfFault.DISCUSSION
    if isinstance(error, BadStatusError) and error.status in _OVERLOAD:
        return ReachOfFault.EVERYTHING
    return ReachOfFault.UNCLEAR


def can_second_try_help(error: RequestRejectedError | ConnectionError) -> bool:
    # RequestHelper has already repeated a request without an answer.
    has_answer = isinstance(error, (RequestRejectedError, BadStatusError, NoWebServiceError))
    return has_answer and find_reach_of_fault(error) == ReachOfFault.UNCLEAR


def is_discussion_gone(error: Exception) -> bool:
    """
    Since 3.7, get_discussion_posts() in mod/forum/externallib.php goes on with null if there is no such discussion.
    Before, the error names the table. PHP and Moodle do not translate these parts.
    """
    if not isinstance(error, RequestRejectedError):
        return False
    return 'get_forum_id() on null' in str(error) or (
        error.error_code == 'invalidrecord' and 'forum_discussions' in str(error)
    )


@dataclass(frozen=True)
class SkippedDiscussion:
    # As the list named it last
    discussion: Discussion
    # Of the forum that listed it, which can be gone by now
    course_id: int
    forum_name: str
    # Unix seconds
    first_failure: int
    last_try: int
    # Its posts, if Moodle has sent it since. None as long as it does not.
    post_ids: list[int] | None = None

    @classmethod
    def from_note(cls, discussion_id: int, note: object) -> 'SkippedDiscussion':
        "What is damaged gets a default, because the id is enough to ask for the discussion."
        note = note if isinstance(note, dict) else {}
        subject, forum_name, post_ids = note.get('subject'), note.get('forum_name'), note.get('post_ids')
        time_of_last_post = get_whole_number(note, 'time_of_last_post')
        return cls(
            Discussion(
                discussion_id,
                subject if isinstance(subject, str) else '',
                get_whole_number(note, 'created'),
                time_of_last_post=time_of_last_post,
                time_modified=time_of_last_post,
                start_time=get_whole_number(note, 'start_time'),
                reply_count=get_whole_number(note, 'reply_count'),
            ),
            get_whole_number(note, 'course_id'),
            forum_name if isinstance(forum_name, str) else '',
            get_whole_number(note, 'first_failure'),
            get_whole_number(note, 'last_try'),
            post_ids if isinstance(post_ids, list) and all(type(post_id) is int for post_id in post_ids) else None,
        )

    def to_note(self) -> dict:
        note = {
            'subject': self.discussion.subject,
            'created': self.discussion.created,
            'time_of_last_post': self.discussion.time_of_last_post,
            'start_time': self.discussion.start_time,
            'reply_count': self.discussion.reply_count,
            'course_id': self.course_id,
            'forum_name': self.forum_name,
            'first_failure': self.first_failure,
            'last_try': self.last_try,
        }
        return note if self.post_ids is None else {**note, 'post_ids': self.post_ids}

    def is_due(self, now: int, is_forum_read: bool) -> bool:
        return (
            self.post_ids is not None
            or (is_forum_read and now - self.first_failure < MAX_WAIT_SECONDS)
            # A wrong clock can have set a time in the future.
            or abs(now - self.last_try) >= SECONDS_BETWEEN_LATER_TRIES
        )


class SkippedDiscussions:
    """
    An entry stays until the archive has the posts, not only until Moodle sends them: a preview saves nothing, and a run
    can be killed.
    """

    def __init__(self, note: dict | None, saved_posts: SavedPosts, course_id: int = 0, forum_name: str = ''):
        """
        @param note: None if it could not be loaded. Then it must not be replaced.
        @param course_id: It and the name are noted for new entries. They are not needed if the forum is not read.
        """
        self._course_id = course_id
        self._forum_name = forum_name
        self.is_loaded = note is not None
        self._loaded_note = note or {}
        self._entries: dict[int, SkippedDiscussion] = {}
        self._listed_ids: set[int] = set()
        for key, note_of_discussion in self._loaded_note.items():
            discussion_id = parse_whole_number(key)
            if discussion_id is None:
                logging.warning('A damaged note about a skipped discussion is ignored: %r', key)
                continue
            entry = SkippedDiscussion.from_note(discussion_id, note_of_discussion)
            if entry.post_ids is None or not saved_posts.has_all(entry.post_ids):
                self._entries[discussion_id] = entry

    def __contains__(self, discussion_id: int) -> bool:
        return discussion_id in self._entries

    @property
    def forum_name(self) -> str:
        "As it was when its first discussion was skipped"
        return next((entry.forum_name for entry in self._entries.values()), '')

    @property
    def ids(self) -> set[int]:
        return set(self._entries)

    @property
    def must_be_saved(self) -> bool:
        return self.to_note() != self._loaded_note

    def to_note(self) -> dict:
        return {str(discussion_id): entry.to_note() for discussion_id, entry in self._entries.items()}

    def update(self, listed: Discussion) -> None:
        "Call it for each noted discussion that Moodle lists."
        discussion_id = listed.discussion_id
        self._listed_ids.add(discussion_id)
        self._entries[discussion_id] = replace(self._entries[discussion_id], discussion=listed)

    def is_listed(self, discussion_id: int) -> bool:
        return discussion_id in self._listed_ids

    def find_due(self, server_time: int | None, other_than: Collection[int] = ()) -> list[Discussion]:
        "@return: The discussions to ask for in this sync, without regard to the list"
        return self._find_due(server_time, lambda entry: entry.discussion.discussion_id not in other_than, True)

    def find_due_without_forum(
        self, server_time: int | None, course_ids: Collection[int], other_than: Collection[int]
    ) -> list[Discussion]:
        """
        Like find_due(), if the forum is not read any more. Then they are asked for once a day from the start.
        @param course_ids: The courses that are read. A teacher can move a discussion only within its course.
        """
        return self._find_due(
            server_time,
            lambda entry: entry.course_id in course_ids and entry.discussion.discussion_id not in other_than,
            False,
        )

    def _find_due(
        self, server_time: int | None, is_wanted: Callable[[SkippedDiscussion], bool], is_forum_read: bool
    ) -> list[Discussion]:
        now = get_now(server_time)
        due = [entry for entry in self._entries.values() if is_wanted(entry) and entry.is_due(now, is_forum_read)]
        # Those that Moodle sends again come first, then those that wait longest.
        due.sort(key=lambda entry: (entry.post_ids is None, entry.last_try, entry.discussion.discussion_id))
        return [entry.discussion for entry in due[:MOST_TRIES_PER_SYNC]]

    def add_failure(self, discussion: Discussion, server_time: int | None) -> None:
        now = get_now(server_time)
        entry = self._entries.get(discussion.discussion_id)
        if entry is None:
            entry = SkippedDiscussion(discussion, self._course_id, self._forum_name, first_failure=now, last_try=now)
        self._entries[discussion.discussion_id] = replace(entry, discussion=discussion, last_try=now, post_ids=None)

    def add_success(self, discussion_id: int, post_ids: list[int], server_time: int | None) -> None:
        "Call it after Moodle sent a noted discussion."
        self._entries[discussion_id] = replace(
            self._entries[discussion_id], last_try=get_now(server_time), post_ids=post_ids
        )

    def forget_if_gone(self, discussion_id: int, error: Exception) -> bool:
        "@return: Whether Moodle says that it has the discussion no more, and did not list it either"
        is_gone = discussion_id in self._entries and not self.is_listed(discussion_id) and is_discussion_gone(error)
        if is_gone:
            del self._entries[discussion_id]
        return is_gone
