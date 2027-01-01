"""
Which discussions of forums Moodle did not send, and when they are asked for again. Without this note nothing would
find them later: a normal sync reads the list of discussions only down to the newest saved post.
"""

import logging
from collections.abc import Collection
from dataclasses import dataclass, replace
from enum import Enum, auto
from http import HTTPStatus

from moodle_dl.moodle.answer_fields import get_whole_number, parse_whole_number
from moodle_dl.moodle.error_answers import (
    CODES_FOR_EVERY_REQUEST,
    CODES_FOR_THE_BROWSER,
    NO_ACCESS_TO_THE_COURSE,
)
from moodle_dl.moodle.forum_discussion import Discussion, ForumOfDiscussion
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
    # The one that listed it last. It can be gone by now.
    forum: ForumOfDiscussion
    # Unix seconds. The first failure, or later the first time that Moodle sent posts again
    tried_often_since: int
    last_try: int
    # What Moodle has sent since, by user id, because users of the same archive can see different posts. None as long as
    # it sends nothing, and empty if the user can see no post at the moment.
    posts_of_users: dict[int, list[int] | None]

    @classmethod
    def from_note(cls, discussion_id: int, note: object) -> 'SkippedDiscussion':
        "What is damaged gets a default, because the id is enough to ask for the discussion."
        note = note if isinstance(note, dict) else {}
        subject, forum_name = note.get('subject'), note.get('forum_name')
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
            ForumOfDiscussion(
                get_whole_number(note, 'course_id'),
                get_whole_number(note, 'forum_id'),
                forum_name if isinstance(forum_name, str) else '',
            ),
            get_whole_number(note, 'tried_often_since'),
            get_whole_number(note, 'last_try'),
            _parse_posts_of_users(note.get('posts_of_users')),
        )

    def to_note(self) -> dict:
        return {
            'subject': self.discussion.subject,
            'created': self.discussion.created,
            'time_of_last_post': self.discussion.time_of_last_post,
            'start_time': self.discussion.start_time,
            'reply_count': self.discussion.reply_count,
            'course_id': self.forum.course_id,
            'forum_id': self.forum.forum_id,
            'forum_name': self.forum.name,
            'tried_often_since': self.tried_often_since,
            'last_try': self.last_try,
            'posts_of_users': {str(user_id): post_ids for user_id, post_ids in self.posts_of_users.items()},
        }

    def has_archive_all_for(self, user_id: int, saved_posts: SavedPosts) -> bool:
        post_ids = self.posts_of_users.get(user_id)
        return bool(post_ids) and saved_posts.has_all(post_ids)

    def is_due(self, now: int, user_id: int, is_forum_read: bool, is_listed: bool) -> bool:
        post_ids = self.posts_of_users.get(user_id)
        return (
            # The filters of the student can leave a post out, so it is never saved.
            ((post_ids or (is_forum_read and post_ids is None)) and now - self.tried_often_since < MAX_WAIT_SECONDS)
            # The user can see it again.
            or (is_listed and post_ids == [])
            # A wrong clock can have set a time in the future.
            or abs(now - self.last_try) >= SECONDS_BETWEEN_LATER_TRIES
        )


def _parse_posts_of_users(note: object) -> dict[int, list[int] | None]:
    posts_of_users = {}
    for key, post_ids in note.items() if isinstance(note, dict) else ():
        is_usable = isinstance(post_ids, list) and all(type(post_id) is int for post_id in post_ids)
        user_id = parse_whole_number(key)
        if user_id is not None:
            posts_of_users[user_id] = post_ids if is_usable else None
    return posts_of_users


class SkippedDiscussions:
    """
    Those of all forums of the archive. An entry stays until the archive has the posts that each refused user can see,
    not only until Moodle sends them: a preview saves nothing, and a run can be killed.
    """

    def __init__(self, note: dict | None, saved_posts: SavedPosts, user_id: int):
        "@param note: None if it could not be loaded. Then it must not be replaced."
        self._saved_posts = saved_posts
        self._user_id = user_id
        self.is_loaded = note is not None
        self._entries: dict[int, SkippedDiscussion] = {}
        self._listed_ids: set[int] = set()
        self._ids_asked_in_this_run: set[int] = set()
        for key, note_of_discussion in (note or {}).items():
            discussion_id = parse_whole_number(key)
            if discussion_id is None:
                logging.warning('A damaged note about a skipped discussion is ignored: %r', key)
                continue
            entry = SkippedDiscussion.from_note(discussion_id, note_of_discussion)
            user_ids = entry.posts_of_users
            if not user_ids or not all(entry.has_archive_all_for(user, saved_posts) for user in user_ids):
                self._entries[discussion_id] = entry

    def __contains__(self, discussion_id: int) -> bool:
        "Whether the archive can lack a post for this user. What only another user misses is a normal discussion."
        entry = self._entries.get(discussion_id)
        return entry is not None and not entry.has_archive_all_for(self._user_id, self._saved_posts)

    @property
    def ids(self) -> set[int]:
        return {discussion_id for discussion_id in self._entries if discussion_id in self}

    def to_note(self) -> dict:
        return {str(discussion_id): entry.to_note() for discussion_id, entry in self._entries.items()}

    def get_forum(self, discussion_id: int) -> ForumOfDiscussion:
        return self._entries[discussion_id].forum

    def update(self, listed: Discussion, forum: ForumOfDiscussion) -> None:
        "Call it for each noted discussion that Moodle lists."
        discussion_id = listed.discussion_id
        self._listed_ids.add(discussion_id)
        self._entries[discussion_id] = replace(self._entries[discussion_id], discussion=listed, forum=forum)

    def find_due(
        self,
        server_time: int | None,
        course_ids: Collection[int],
        read_forum_ids: Collection[int],
        left_forum_ids: Collection[int],
    ) -> list[Discussion]:
        """
        @param course_ids: The courses that are read. A teacher can move a discussion only within its course.
        @param read_forum_ids: A discussion of another forum is asked for once a day from the start.
        @param left_forum_ids: Those that are left for the next run, and their discussions with them
        @return: The discussions to ask for after all forums are read
        """
        now = get_now(server_time)
        due = [
            entry
            for discussion_id, entry in self._entries.items()
            if discussion_id in self
            and discussion_id not in self._ids_asked_in_this_run
            # 0 if the note is damaged
            and entry.forum.course_id in {0, *course_ids}
            and entry.forum.forum_id not in left_forum_ids
            and entry.is_due(
                now, self._user_id, entry.forum.forum_id in read_forum_ids, discussion_id in self._listed_ids
            )
        ]
        # Those that wait longest come first.
        due.sort(key=lambda entry: (entry.last_try, entry.discussion.discussion_id))
        due_of_forums: dict[int, list[Discussion]] = {}
        for entry in due:
            due_of_forums.setdefault(entry.forum.forum_id, []).append(entry.discussion)
        return [discussion for of_forum in due_of_forums.values() for discussion in of_forum[:MOST_TRIES_PER_SYNC]]

    def add_failure(self, discussion: Discussion, forum: ForumOfDiscussion, server_time: int | None) -> None:
        now = get_now(server_time)
        discussion_id = discussion.discussion_id
        tried_often_since = self._entries[discussion_id].tried_often_since if discussion_id in self else now
        self._set_entry(discussion, forum, tried_often_since, now, None)

    def add_success(self, discussion: Discussion, post_ids: list[int], server_time: int | None) -> None:
        """
        Call it after Moodle sent a noted discussion.
        @param post_ids: Those that the user can see. If there are none, it is asked for again once a day.
        """
        entry = self._entries[discussion.discussion_id]
        now = get_now(server_time)
        is_first_success = bool(post_ids) and not entry.posts_of_users.get(self._user_id)
        tried_often_since = now if is_first_success else entry.tried_often_since
        self._set_entry(discussion, entry.forum, tried_often_since, now, post_ids)

    def _set_entry(
        self,
        discussion: Discussion,
        forum: ForumOfDiscussion,
        tried_often_since: int,
        last_try: int,
        post_ids: list[int] | None,
    ) -> None:
        entry = self._entries.get(discussion.discussion_id)
        posts_of_users = {**(entry.posts_of_users if entry is not None else {}), self._user_id: post_ids}
        self._entries[discussion.discussion_id] = SkippedDiscussion(
            discussion, forum, tried_often_since, last_try, posts_of_users
        )
        self._ids_asked_in_this_run.add(discussion.discussion_id)

    def forget_if_gone(self, discussion_id: int, error: Exception) -> bool:
        "@return: Whether Moodle says that it has the discussion no more, and did not list it either"
        is_gone = discussion_id in self._entries and discussion_id not in self._listed_ids and is_discussion_gone(error)
        if is_gone:
            del self._entries[discussion_id]
        return is_gone
