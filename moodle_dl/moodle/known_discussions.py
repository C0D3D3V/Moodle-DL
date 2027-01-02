"""
What is known about the discussions of a forum since they were read, also which of them can show hidden answers soon.

In a question and answer forum, Moodle hides the answers of others until some time after the student has written an
answer to the same question, 30 minutes by default. Nothing in the list of discussions changes when they become visible.
"""

import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import StrEnum

from moodle_dl.moodle.saved_posts import SavedPosts

# How long an answer is waited for after the own one, and how long a discussion is tried again in each sync after Moodle
# first refused it. It is longer than any usual time for editing a post, after which Moodle shows the other answers.
MAX_WAIT_SECONDS = 7 * 24 * 60 * 60


class HiddenAnswers(StrEnum):
    # Nothing is hidden any more, but maybe only a preview saw it.
    ALL_SEEN = 'all seen'
    # An own answer raises the time of the discussion, so until then there is nothing to look for.
    NEED_OWN_ANSWER = 'need own answer'
    VISIBLE_SOON = 'visible soon'


@dataclass(frozen=True)
class KnownDiscussion:
    # Unix seconds. Newer posts were not there yet.
    includes_posts_until: int
    # Those that the student can see. A preview reads them, but does not save them.
    post_ids: list[int]
    # None if no hidden ones were ever seen
    hidden_answers: HiddenAnswers | None = None
    # Unix seconds of the first sync that waited for it and could not read it, None after a successful reading
    unread_since: int | None = None

    @classmethod
    def from_note(cls, note: list) -> 'KnownDiscussion':
        "Raises TypeError, ValueError or OverflowError if the note is damaged."
        includes_posts_until, post_ids, *others = note
        hidden_answers = HiddenAnswers(others[0]) if others else None
        unread_since = int(others[1]) if len(others) > 1 else None
        return cls(int(includes_posts_until), [int(post_id) for post_id in post_ids], hidden_answers, unread_since)

    def to_note(self) -> list:
        others = [value for value in (self.hidden_answers, self.unread_since) if value is not None]
        return [self.includes_posts_until, self.post_ids, *others]


class KnownForum:
    "It is stored as one note, so what it says about a discussion always fits together."

    def __init__(self, note: dict | None, is_question_forum: bool):
        "@param note: None if it could not be loaded. Then it must not be replaced."
        self.is_question_forum = is_question_forum
        self.discussions: dict[int, KnownDiscussion] = {}
        self._loaded_note = note
        for discussion_id, note_of_discussion in (note or {}).items():
            try:
                self.discussions[int(discussion_id)] = KnownDiscussion.from_note(note_of_discussion)
            except (TypeError, ValueError, OverflowError):
                logging.debug('Ignored a damaged note about the discussion %r', discussion_id)

    @property
    def must_be_saved(self) -> bool:
        return self._loaded_note is not None and self.to_note() != self._loaded_note

    def to_note(self) -> dict:
        return {str(discussion_id): known.to_note() for discussion_id, known in self.discussions.items()}

    def _get_hidden_answers(self, discussion_id: int) -> HiddenAnswers | None:
        known = self.discussions.get(discussion_id)
        return None if known is None else known.hidden_answers

    def needs_own_answer(self, discussion_id: int) -> bool:
        return self.is_question_forum and self._get_hidden_answers(discussion_id) == HiddenAnswers.NEED_OWN_ANSWER

    def get_waiting_ids(self, saved_posts: SavedPosts) -> set[int]:
        "@return: The discussions that can have new visible posts although their time in the list is the same"
        waiting_states = {HiddenAnswers.VISIBLE_SOON}
        if not self.is_question_forum:
            # A teacher has changed the type of the forum. Then everybody sees all posts.
            waiting_states.add(HiddenAnswers.NEED_OWN_ANSWER)
        return {
            discussion_id
            for discussion_id, known in self.discussions.items()
            if known.hidden_answers in waiting_states
            or (known.hidden_answers is not None and not saved_posts.has_all(known.post_ids))
        }

    def remember(
        self,
        discussion_id: int,
        includes_posts_until: int,
        post_ids: list[int],
        has_hidden_answers: bool,
        time_of_own_answer: int | None,
        server_time: int | None,
    ) -> None:
        """
        Call it after the posts of a discussion were read.
        @param time_of_own_answer: Unix seconds of the first one, None if there is none
        @param server_time: Unix seconds, None if the server did not tell it
        """
        hidden_answers = None
        if self.is_question_forum and has_hidden_answers:
            is_soon = time_of_own_answer is not None and not _is_wait_over(time_of_own_answer, server_time)
            hidden_answers = HiddenAnswers.VISIBLE_SOON if is_soon else HiddenAnswers.NEED_OWN_ANSWER
        elif self._get_hidden_answers(discussion_id) is not None:
            hidden_answers = HiddenAnswers.ALL_SEEN
        self.discussions[discussion_id] = KnownDiscussion(includes_posts_until, post_ids, hidden_answers)

    def forget_lost(self, unlisted_ids: Iterable[int], unread_ids: Iterable[int], server_time: int | None) -> None:
        """
        A page or discussion that Moodle refuses for good must not cost requests in each sync for ever.
        @param unlisted_ids: The discussions that Moodle does not list any more
        @param unread_ids: Those that wait and could not be read in this sync
        """
        for discussion_id in unlisted_ids:
            self.discussions.pop(discussion_id, None)
        for discussion_id in self.discussions.keys() & unread_ids:
            known = self.discussions[discussion_id]
            unread_since = get_now(server_time) if known.unread_since is None else known.unread_since
            if _is_wait_over(unread_since, server_time):
                del self.discussions[discussion_id]
            else:
                self.discussions[discussion_id] = replace(known, unread_since=unread_since)


def get_now(server_time: int | None) -> int:
    "@param server_time: Unix seconds of the clock of the server, None if it did not tell them"
    return int(time.time()) if server_time is None else server_time


def _is_wait_over(since: int, server_time: int | None) -> bool:
    return get_now(server_time) - since >= MAX_WAIT_SECONDS
