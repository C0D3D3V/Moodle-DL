"""
What is known about the discussions of a forum since they were read, also which of them can show hidden answers soon.

In a question and answer forum, Moodle hides the answers of others until some time after the student has written an
answer to the same question, 30 minutes by default. Nothing in the list of discussions changes when they become visible.
"""

import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from moodle_dl.moodle.saved_posts import SavedPosts

# Longer than any usual time for editing a post, which Moodle waits before it shows the other answers.
MAX_WAIT_AFTER_OWN_ANSWER_SECONDS = 7 * 24 * 60 * 60
# A page or discussion that Moodle refuses for good must not cost requests in each sync for ever.
MAX_FAILED_SEARCHES = 10


class HiddenAnswers(StrEnum):
    NONE = 'none'
    # An own answer raises the time of the discussion, so until then there is nothing to look for.
    NEED_OWN_ANSWER = 'need own answer'
    VISIBLE_SOON = 'visible soon'

    @classmethod
    def from_time_of_own_answer(cls, time_of_own_answer: int | None, server_time: int | None) -> 'HiddenAnswers':
        """
        @param time_of_own_answer: Unix seconds of the first one, None if there is none
        @param server_time: Unix seconds, None if the server did not tell it
        """
        now = time.time() if server_time is None else server_time
        is_soon = time_of_own_answer is not None and now - time_of_own_answer < MAX_WAIT_AFTER_OWN_ANSWER_SECONDS
        return cls.VISIBLE_SOON if is_soon else cls.NEED_OWN_ANSWER


@dataclass(frozen=True)
class KnownDiscussion:
    # Unix seconds. Newer posts were not there yet.
    includes_posts_until: int
    # Those that the student can see. A preview reads them, but does not save them.
    post_ids: list[int]
    # None if nobody looked for them, as in all other types of forums
    hidden_answers: HiddenAnswers | None = None

    @classmethod
    def from_note(cls, note: list) -> 'KnownDiscussion':
        "Raises TypeError, ValueError or OverflowError if the note is damaged."
        includes_posts_until, post_ids, *others = note
        hidden_answers = HiddenAnswers(others[0]) if others else None
        return cls(int(includes_posts_until), [int(post_id) for post_id in post_ids], hidden_answers)

    def to_note(self) -> list:
        note = [self.includes_posts_until, self.post_ids]
        return note if self.hidden_answers is None else [*note, self.hidden_answers]


@dataclass
class KnownForum:
    "It is stored as one note, so what it says about a discussion always fits together."

    is_question_forum: bool
    discussions: dict[int, KnownDiscussion] = field(default_factory=dict)
    # Whether the whole list of a question and answer forum was searched for answers that older versions missed
    is_searched: bool = False
    # Without a successful one in between
    failed_searches: int = 0
    _loaded_note: dict = field(default_factory=dict)

    @classmethod
    def from_note(cls, note: dict, is_question_forum: bool) -> 'KnownForum':
        failed_searches = note.get('failed_searches')
        known = cls(
            is_question_forum,
            is_searched=note.get('is_searched') is True,
            failed_searches=failed_searches if isinstance(failed_searches, int) else 0,
            _loaded_note=note,
        )
        for discussion_id, note_of_discussion in note.items():
            if not discussion_id.isdecimal():
                continue
            try:
                known.discussions[int(discussion_id)] = KnownDiscussion.from_note(note_of_discussion)
            except (TypeError, ValueError, OverflowError):
                logging.debug('Ignored a damaged note about the discussion %r', discussion_id)
        return known

    @property
    def is_changed(self) -> bool:
        return self.to_note() != self._loaded_note

    def to_note(self) -> dict:
        note = {str(discussion_id): known.to_note() for discussion_id, known in self.discussions.items()}
        if self.is_searched:
            note['is_searched'] = True
        if self.failed_searches:
            note['failed_searches'] = self.failed_searches
        return note

    @property
    def is_first_search(self) -> bool:
        return self.is_question_forum and not self.is_searched

    def _get_hidden_answers(self, discussion_id: int) -> HiddenAnswers | None:
        known = self.discussions.get(discussion_id)
        return None if known is None else known.hidden_answers

    def needs_own_answer(self, discussion_id: int) -> bool:
        return self.is_question_forum and self._get_hidden_answers(discussion_id) == HiddenAnswers.NEED_OWN_ANSWER

    def is_never_searched(self, discussion_id: int, reply_count: int) -> bool:
        "Whether it can have answers that older versions missed"
        return self.is_first_search and reply_count > 0 and self._get_hidden_answers(discussion_id) is None

    def get_ids_to_search(self, saved_posts: SavedPosts) -> set[int]:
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
        self, discussion_id: int, includes_posts_until: int, post_ids: list[int], hidden_answers: HiddenAnswers
    ) -> None:
        "Call it after the posts of a discussion were read. For the parameters see KnownDiscussion."
        if not self.is_question_forum:
            was_searched = self._get_hidden_answers(discussion_id) is not None
            hidden_answers = HiddenAnswers.NONE if was_searched else None
        self.discussions[discussion_id] = KnownDiscussion(includes_posts_until, post_ids, hidden_answers)

    def forget(self, discussion_ids: Iterable[int]) -> None:
        for discussion_id in discussion_ids:
            self.discussions.pop(discussion_id, None)

    def finish_search(self, is_interrupted: bool, unread_ids: Iterable[int]) -> None:
        """
        Call it at the end of each sync. A search that failed is repeated by the next syncs, but not for ever.
        @param unread_ids: The discussions that were searched for and could not be read
        """
        unread_ids = list(unread_ids)
        if (is_interrupted or unread_ids) and self.failed_searches + 1 < MAX_FAILED_SEARCHES:
            self.failed_searches += 1
            return
        self.forget(unread_ids)
        self.failed_searches = 0
        self.is_searched = self.is_searched or self.is_question_forum
