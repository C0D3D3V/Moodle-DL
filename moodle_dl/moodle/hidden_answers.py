"""
Answers in question and answer forums that Moodle hides. They become visible some time after the student has written an
answer to the same question, 30 minutes by default. Nothing in the list of discussions changes at that moment.
"""

import time
from collections.abc import Callable, Collection
from enum import StrEnum

# Longer than any usual time for editing a post, which Moodle waits before it shows the other answers.
MAX_WAIT_AFTER_OWN_ANSWER_SECONDS = 7 * 24 * 60 * 60


class HiddenAnswersState(StrEnum):
    # An own answer raises the time of the discussion, so until then there is nothing to look for.
    NEED_OWN_ANSWER = 'need own answer'
    VISIBLE_SOON = 'visible soon'
    # They were seen, but the archive lacks them, for example after a preview.
    NOT_SAVED = 'not saved'


class HiddenAnswers:
    "What is known about the hidden answers of one forum. It is stored as a note, see to_note()."

    def __init__(self, note: dict, is_question_forum: bool):
        self.is_question_forum = is_question_forum
        self._loaded_note = note
        # Nobody looked for answers that older versions missed.
        self.is_first_search = is_question_forum and not note
        self._state_of: dict[int, HiddenAnswersState] = {}
        states = note.get('discussions')
        for discussion_id, state in states.items() if isinstance(states, dict) else ():
            if discussion_id.isdecimal() and state in list(HiddenAnswersState):
                self._state_of[int(discussion_id)] = HiddenAnswersState(state)

    @property
    def is_changed(self) -> bool:
        return self.to_note() != self._loaded_note

    def to_note(self) -> dict:
        "@return: Empty if the forum never had hidden answers"
        if not (self.is_question_forum or self._state_of):
            return {}
        return {'discussions': {str(discussion_id): state for discussion_id, state in self._state_of.items()}}

    def get_discussions_to_read(self) -> set[int]:
        "@return: Those that can have new visible posts although their time in the list is the same"
        return {
            discussion_id
            for discussion_id, state in self._state_of.items()
            # A teacher can change the type of the forum. Then everybody sees all posts.
            if state != HiddenAnswersState.NEED_OWN_ANSWER or not self.is_question_forum
        }

    def need_own_answer(self, discussion_id: int) -> bool:
        return self.is_question_forum and self._state_of.get(discussion_id) == HiddenAnswersState.NEED_OWN_ANSWER

    def forget_saved(self, is_saved: Callable[[int], bool]) -> None:
        "@param is_saved: Whether the archive has by now all posts of the discussion with this id that were seen"
        self.forget(
            [
                discussion_id
                for discussion_id, state in self._state_of.items()
                if state == HiddenAnswersState.NOT_SAVED and is_saved(discussion_id)
            ]
        )

    def forget(self, discussion_ids: Collection[int]) -> None:
        for discussion_id in discussion_ids:
            self._state_of.pop(discussion_id, None)

    def update(
        self,
        discussion_id: int,
        has_hidden_answers: bool,
        time_of_own_answer: int | None,
        is_saved: bool,
        server_time: int | None,
    ) -> None:
        """
        Call it after the posts of a discussion were read.
        @param time_of_own_answer: Unix seconds of the first one, None if there is none
        @param is_saved: Whether the archive has all visible posts
        @param server_time: Unix seconds, None if the server did not tell it
        """
        self.forget([discussion_id])
        if self.is_question_forum and has_hidden_answers:
            now = time.time() if server_time is None else server_time
            is_soon = time_of_own_answer is not None and now - time_of_own_answer < MAX_WAIT_AFTER_OWN_ANSWER_SECONDS
            state = HiddenAnswersState.VISIBLE_SOON if is_soon else HiddenAnswersState.NEED_OWN_ANSWER
            self._state_of[discussion_id] = state
        elif not is_saved:
            self._state_of[discussion_id] = HiddenAnswersState.NOT_SAVED
