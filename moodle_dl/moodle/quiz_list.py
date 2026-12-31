"""
Asks for the list of quizzes only after a change, because Moodle then logs "access prevented" in the name of the student
for each quiz that needs the Safe Exam Browser.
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
        @return: The quizzes by course id, see _select_quiz(). A course is missing if Moodle refused its list and
            nothing is known about it.
        """
        course_ids = list(visible_ids_of_courses)
        loaded = await asyncio.gather(*[self.notes.load_note(course_id, NAME_OF_NOTE) for course_id in course_ids])
        # None if the database can not be read. Then nothing may be stored.
        notes = dict(zip(course_ids, loaded, strict=True))
        known = {course_id: note for course_id, note in notes.items() if note and _is_usable(note)}

        if ask_for_all or self.moodle_version < FIRST_VERSION_WITH_UPDATES:
            outdated = course_ids
        else:
            is_outdated = await asyncio.gather(
                *[
                    self._is_outdated(course_id, known.get(course_id), visible_ids_of_courses[course_id])
                    for course_id in course_ids
                ]
            )
            outdated = [course_id for course_id, is_old in zip(course_ids, is_outdated, strict=True) if is_old]

        quizzes_of_courses = {course_id: note['quizzes'] for course_id, note in known.items()}
        if not outdated:
            return quizzes_of_courses
        try:
            fetched, changes_until = await self._ask(outdated)
        except RequestRejectedError as err:
            logging.warning('Moodle refuses the list of quizzes, so their last known state is kept: %s', err)
            return {
                course_id: _without_gone_quizzes(note, visible_ids_of_courses[course_id])
                for course_id, note in known.items()
            }

        for course_id, quizzes in fetched.items():
            quizzes_of_courses[course_id] = quizzes
            if notes[course_id] is None:
                continue
            listed_ids = {quiz['coursemodule'] for quiz in quizzes}
            note = {
                'quizzes': quizzes,
                # Without a quiz that Moodle left out, so that the next sync asks for it again
                'visible_ids': sorted(listed_ids.intersection(visible_ids_of_courses[course_id])),
                'includes_changes_until': changes_until,
            }
            await self.notes.save_note(course_id, NAME_OF_NOTE, note)
        return quizzes_of_courses

    async def _is_outdated(self, course_id: int, note: dict | None, visible_ids: Collection[int]) -> bool:
        if note is None or set(note['visible_ids']) != set(visible_ids):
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
        "@return: The quizzes by course id, and until when changes are included for sure"
        data = {'courseids': {str(position): course_id for position, course_id in enumerate(course_ids)}}
        answer, server_time = await self.client.async_post_with_server_time(LIST_FUNCTION, data)
        if not isinstance(answer, dict):
            raise RequestRejectedError(f'Moodle answered {LIST_FUNCTION} with something else than an object.')
        quizzes_of_courses = {course_id: [] for course_id in course_ids}
        for quiz in get_objects(censor_nested(answer, censor_registered), 'quizzes'):
            course_id = get_number(quiz, 'course')
            if course_id in quizzes_of_courses:
                quizzes_of_courses[course_id].append(_select_quiz(quiz))
        return quizzes_of_courses, includes_changes_until(server_time)


def _select_quiz(quiz: dict) -> dict:
    name = get_text(quiz, 'name')
    return {
        'id': get_number(quiz, 'id') or 0,
        'coursemodule': get_number(quiz, 'coursemodule') or 0,
        'name': name if name is not None else 'unnamed quiz',
        'intro': get_text(quiz, 'intro') or '',
        'introfiles': select_files(quiz, 'introfiles'),
    }


def _without_gone_quizzes(note: dict, visible_ids: Collection[int]) -> list[dict]:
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
