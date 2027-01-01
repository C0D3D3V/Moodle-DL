"""
Which discussions of a forum Moodle did not send, and when they are asked for again. Without this note nothing would
find them later: a normal sync reads the list of discussions only down to the newest saved post.
"""

import logging
import time
from collections.abc import Collection
from dataclasses import dataclass, replace
from enum import Enum, auto
from http import HTTPStatus

from moodle_dl.moodle.answer_fields import parse_whole_number
from moodle_dl.moodle.error_answers import (
    CODES_FOR_EVERY_REQUEST,
    CODES_FOR_THE_BROWSER,
    NO_ACCESS_TO_THE_COURSE,
)
from moodle_dl.moodle.forum_discussion import Discussion, get_whole_number
from moodle_dl.moodle.request_helper import (
    BadStatusError,
    BusyMoodleError,
    NoWebServiceError,
    RequestRejectedError,
    RetryableRequestError,
)
from moodle_dl.moodle.saved_posts import SavedPosts

SECONDS_WITH_A_TRY_IN_EACH_SYNC = 7 * 24 * 60 * 60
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
    "An unknown code belongs to the discussion, because Moodle sends none at all for most faults in its data."
    if isinstance(error, (BusyMoodleError, RetryableRequestError)):
        return ReachOfFault.EVERYTHING
    if isinstance(error, RequestRejectedError):
        if error.error_code in _CODES_FOR_EVERYTHING:
            return ReachOfFault.EVERYTHING
        return ReachOfFault.FORUM if error.error_code in _CODES_FOR_THE_FORUM else ReachOfFault.DISCUSSION
    if isinstance(error, BadStatusError) and error.status in _OVERLOAD:
        return ReachOfFault.EVERYTHING
    return ReachOfFault.UNCLEAR


def can_second_try_help(error: RequestRejectedError | ConnectionError) -> bool:
    if isinstance(error, RequestRejectedError):
        return error.error_code != _CODE_OF_A_FAULT_IN_THE_DATA and not is_discussion_gone(error)
    # RequestHelper has already repeated a request without an answer.
    return isinstance(error, (BadStatusError, NoWebServiceError))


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
    # Unix seconds
    first_failure: int
    last_try: int
    # Its posts, if Moodle has sent it since. None as long as it does not.
    post_ids: list[int] | None = None

    @classmethod
    def from_note(cls, discussion_id: int, note: object) -> 'SkippedDiscussion':
        "What is damaged gets a default, because the id is enough to ask for the discussion."
        note = note if isinstance(note, dict) else {}
        subject, post_ids = note.get('subject'), note.get('post_ids')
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
            'first_failure': self.first_failure,
            'last_try': self.last_try,
        }
        return note if self.post_ids is None else {**note, 'post_ids': self.post_ids}

    def is_due(self, now: int) -> bool:
        return (
            self.post_ids is not None
            or now - self.first_failure < SECONDS_WITH_A_TRY_IN_EACH_SYNC
            # A wrong clock can have set a time in the future.
            or abs(now - self.last_try) >= SECONDS_BETWEEN_LATER_TRIES
        )


class SkippedDiscussions:
    """
    An entry stays until the archive has the posts, not only until Moodle sends them: a preview saves nothing, and a run
    can be killed.
    """

    def __init__(self, note: dict | None, saved_posts: SavedPosts):
        "@param note: None if it could not be loaded. Then it must not be replaced."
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
        now = _get_now(server_time)
        due = [entry for key, entry in self._entries.items() if key not in other_than and entry.is_due(now)]
        # Those that Moodle sends again come first, then those that wait longest.
        due.sort(key=lambda entry: (entry.post_ids is None, entry.last_try, entry.discussion.discussion_id))
        return [entry.discussion for entry in due[:MOST_TRIES_PER_SYNC]]

    def add_failure(self, discussion: Discussion, server_time: int | None) -> None:
        now = _get_now(server_time)
        entry = self._entries.get(discussion.discussion_id)
        first_failure = now if entry is None else entry.first_failure
        self._entries[discussion.discussion_id] = SkippedDiscussion(discussion, first_failure, now)

    def add_success(self, discussion_id: int, post_ids: list[int], server_time: int | None) -> None:
        "Call it after Moodle sent a noted discussion."
        self._entries[discussion_id] = replace(
            self._entries[discussion_id], last_try=_get_now(server_time), post_ids=post_ids
        )

    def forget_if_gone(self, discussion_id: int, error: Exception) -> bool:
        "@return: Whether Moodle says that it has the discussion no more, and did not list it either"
        is_gone = discussion_id in self._entries and not self.is_listed(discussion_id) and is_discussion_gone(error)
        if is_gone:
            del self._entries[discussion_id]
        return is_gone


def _get_now(server_time: int | None) -> int:
    return int(time.time()) if server_time is None else server_time
