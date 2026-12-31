"""
Asks for the lists of quizzes. For each quiz that needs the Safe Exam Browser, Moodle then logs "access prevented" in
the name of the student. The list does not say why a quiz can not be opened, so each course with a quiz that the student
can not open is asked only after a change.
"""

import asyncio
import logging
from collections.abc import Collection, Mapping

from moodle_dl.censoring import censor_nested, censor_registered
from moodle_dl.moodle.activity_updates import FIRST_VERSION_WITH_UPDATES, fetch_activity_updates
from moodle_dl.moodle.answer_fields import get_number, get_objects, get_text, select_files
from moodle_dl.moodle.remembered_answers import RememberedAnswers, includes_changes_until
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError

LIST_FUNCTION = 'mod_quiz_get_quizzes_by_courses'
# A note belongs to a course, so its id takes the place of the course module id.
NAME_OF_NOTE = 'quizzes of the course'
# Moodle also reports attempts, grades, questions and completion, which change nothing in the list.
AREAS_OF_THE_LIST = frozenset({'configuration', 'introfiles'})


class QuizList:
    def __init__(self, client: RequestHelper, moodle_version: int, notes: RememberedAnswers):
        self.client = client
        self.moodle_version = moodle_version
        self.notes = notes

    async def fetch(self, visible_ids_of_courses: Mapping[int, Collection[int]], ask_for_all: bool) -> dict[int, list]:
        """
        @param visible_ids_of_courses: By course id, the course module ids of the quizzes on the course page that the
            student can open
        @return: By course id, what is known about its quizzes, see _select_quiz(). If Moodle refused the list, new
            quizzes are missing, and also each course of which nothing is noted.
        """
        course_ids = list(visible_ids_of_courses)
        loaded = await asyncio.gather(*[self._load_note(course_id) for course_id in course_ids])
        notes = dict(zip(course_ids, loaded, strict=True))
        if ask_for_all or self.moodle_version < FIRST_VERSION_WITH_UPDATES:
            to_ask = course_ids
        else:
            answers = await asyncio.gather(
                *[self._must_ask(id_, notes[id_], visible_ids_of_courses[id_]) for id_ in course_ids]
            )
            to_ask = [course_id for course_id, must_ask in zip(course_ids, answers, strict=True) if must_ask]

        fetched, changes_until = await self._ask(to_ask) if to_ask else ({}, 0)
        result = {}
        for course_id, visible_ids in visible_ids_of_courses.items():
            note = notes[course_id]
            if course_id in fetched:
                result[course_id] = fetched[course_id]
                await self._save_note(course_id, note, fetched[course_id], visible_ids, changes_until)
            elif note:
                result[course_id] = _get_quizzes_that_are_not_gone(note, visible_ids)
        return result

    async def _load_note(self, course_id: int) -> dict | None:
        "@return: Empty if nothing usable is noted, so that the course is asked. None if the database can not be read"
        note = await self.notes.load_note(course_id, NAME_OF_NOTE)
        return note if note is None or _is_usable(note) else {}

    async def _save_note(
        self, course_id: int, old_note: dict | None, quizzes: list[dict], visible_ids: Collection[int], until: int
    ) -> None:
        if old_note is None:
            return
        # Moodle leaves out this field if any rule refuses the access, and the Safe Exam Browser is one of them.
        if any(quiz['hasquestions'] is None for quiz in quizzes):
            # Without a quiz that Moodle left out, so that the next sync asks for it again
            listed_ids = {quiz['coursemodule'] for quiz in quizzes}.intersection(visible_ids)
            note = {'quizzes': quizzes, 'visible_ids': sorted(listed_ids), 'includes_changes_until': until}
            await self.notes.save_note(course_id, NAME_OF_NOTE, note)
        elif old_note:
            await self.notes.save_note(course_id, NAME_OF_NOTE, {})

    async def _must_ask(self, course_id: int, note: dict | None, visible_ids: Collection[int]) -> bool:
        if note is None:
            return False
        if not note or set(note['visible_ids']) != set(visible_ids):
            return True
        since_of_quiz = {quiz['coursemodule']: note['includes_changes_until'] for quiz in note['quizzes']}
        updates = await fetch_activity_updates(self.client, self.moodle_version, course_id, since_of_quiz)
        if updates.unknown:
            logging.info(
                'Moodle does not say whether these quizzes of course %d changed: %s. Their last known introduction is'
                ' used. A full sync reads it again.',
                course_id,
                ', '.join(map(str, sorted(updates.unknown))),
            )
        return any(areas & AREAS_OF_THE_LIST for areas in updates.changed_areas.values())

    async def _ask(self, course_ids: list[int]) -> tuple[dict[int, list[dict]], int]:
        "@return: The quizzes of each course that Moodle did not refuse, and until when changes are included for sure"
        data = {'courseids': {str(position): course_id for position, course_id in enumerate(course_ids)}}
        try:
            answer, server_time = await self.client.async_post_with_server_time(LIST_FUNCTION, data)
            if not isinstance(answer, dict):
                raise RequestRejectedError(f'Moodle answered {LIST_FUNCTION} with something else than an object.')
            quizzes = get_objects(censor_nested(answer, censor_registered), 'quizzes')
        except RequestRejectedError as err:
            logging.warning('Moodle refuses the list of quizzes, so their last known state is kept: %s', err)
            return {}, 0

        result = {}
        for course_id in course_ids:
            try:
                result[course_id] = [_select_quiz(quiz) for quiz in quizzes if quiz.get('course') == course_id]
            except RequestRejectedError as err:
                logging.warning('The quizzes of course %d can not be read: %s', course_id, err)
        return result, includes_changes_until(server_time)


def _select_quiz(quiz: dict) -> dict:
    name = get_text(quiz, 'name')
    return {
        'id': get_number(quiz, 'id') or 0,
        'coursemodule': get_number(quiz, 'coursemodule') or 0,
        'name': name if name is not None else 'unnamed quiz',
        'intro': get_text(quiz, 'intro') or '',
        'introfiles': select_files(quiz, 'introfiles'),
        'hasquestions': get_number(quiz, 'hasquestions'),
    }


def _get_quizzes_that_are_not_gone(note: dict, visible_ids: Collection[int]) -> list[dict]:
    "The files of a hidden quiz would move to the folder for quizzes that are not on the course page."
    gone_ids = set(note['visible_ids']).difference(visible_ids)
    return [quiz for quiz in note['quizzes'] if quiz['coursemodule'] not in gone_ids]


def _is_usable(note: dict) -> bool:
    try:
        return (
            all(_select_quiz(quiz) == quiz for quiz in get_objects(note, 'quizzes'))
            and all(isinstance(module_id, int) for module_id in note['visible_ids'])
            and isinstance(note['includes_changes_until'], int)
        )
    except (RequestRejectedError, KeyError, TypeError):
        return False
