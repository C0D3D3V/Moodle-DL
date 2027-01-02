"""
Asks for the lists of quizzes. For each quiz that needs the Safe Exam Browser, Moodle then logs "access prevented" in
the name of the student. The list does not say why a quiz can not be opened, so each course with a quiz that the student
can not open is asked only after a change. If its open attempts are wanted, quiz_rules.py finds out why.
"""

import asyncio
import logging
from collections.abc import Callable, Collection, Mapping
from functools import partial
from typing import NamedTuple

from moodle_dl.censoring import censor_nested, censor_registered
from moodle_dl.http_connections import gather_or_cancel
from moodle_dl.moodle.activity_updates import FIRST_VERSION_WITH_UPDATES, ActivityUpdates, fetch_activity_updates
from moodle_dl.moodle.answer_fields import get_number, get_objects, get_text, select_files
from moodle_dl.moodle.quiz_rules import (
    RulesOfQuiz,
    ask_for_missing_rules,
    blocked_quizzes,
    find_quizzes_that_can_log,
    rules_from_note,
    rules_to_note,
)
from moodle_dl.moodle.remembered_answers import RememberedAnswers, includes_changes_until
from moodle_dl.moodle.request_helper import RequestHelper, RequestRejectedError

LIST_FUNCTION = 'mod_quiz_get_quizzes_by_courses'
# A note belongs to a course, so its id takes the place of the course module id.
NAME_OF_NOTE = 'quizzes of the course'
# Moodle also reports attempts, grades, questions and completion, which change nothing in the list.
AREAS_OF_THE_LIST = frozenset({'configuration', 'introfiles'})


class QuizzesOfCourse(NamedTuple):
    # See _select_quiz()
    quizzes: list[dict]
    # The names of the quizzes for which Moodle can log a refused access each time the list is asked for
    names_of_logged: list[str]


class _Answer(NamedTuple):
    # By course id. Without the courses whose quizzes can not be read
    quizzes: dict[int, list[dict]]
    # As Moodle sent them, by course module id (Unix seconds of the server)
    opening_times: dict[int, object]
    server_time: int | None


class _Plan(NamedTuple):
    must_ask: bool
    # What is known about the rules of the quizzes, by course module id
    rules: Mapping[int, RulesOfQuiz]
    # False if they are not needed, if nobody can say whether they changed, or if an answer could not be remembered
    can_use_rules: bool


class QuizList:
    def __init__(self, client: RequestHelper, moodle_version: int, notes: RememberedAnswers):
        self.client = client
        self.moodle_version = moodle_version
        self.notes = notes

    async def fetch(
        self,
        visible_ids_of_courses: Mapping[int, Collection[int]],
        ask_for_all: bool,
        courses_with_open_attempts: Collection[int],
        is_quiz_wanted: Callable[[int, int], bool],
    ) -> dict[int, QuizzesOfCourse]:
        """
        @param visible_ids_of_courses: By course id, the course module ids of the quizzes on the course page that the
            student can open
        @param courses_with_open_attempts: The courses whose open attempts are wanted. Only for them, Moodle is asked
            which rules block a quiz. If none of these rules logs anything, the course is asked in each sync.
        @param is_quiz_wanted: Gets the course id and the course module id. Of a course with a quiz that the student can
            not open, a change of an unwanted quiz is no reason to ask. Its rules matter as long as the course has a
            wanted quiz, because the list can log an entry for each quiz.
        @return: What is known by course id. If Moodle refused the list, new quizzes are missing, and also each course
            of which nothing is noted.
        """
        course_ids = list(visible_ids_of_courses)
        loaded = await asyncio.gather(*[self._load_note(course_id) for course_id in course_ids])
        notes = dict(zip(course_ids, loaded, strict=True))
        is_wanted_in_course = {id_: partial(is_quiz_wanted, id_) for id_ in course_ids}
        planned = await asyncio.gather(
            *[
                self._plan_with_rules(
                    id_, notes[id_], visible_ids_of_courses[id_], ask_for_all, is_wanted_in_course[id_]
                )
                if id_ in courses_with_open_attempts
                and _can_have_wanted_quiz(notes[id_], visible_ids_of_courses[id_], is_wanted_in_course[id_])
                else self._plan(id_, notes[id_], visible_ids_of_courses[id_], ask_for_all, is_wanted_in_course[id_])
                for id_ in course_ids
            ]
        )
        plans = dict(zip(course_ids, planned, strict=True))
        to_ask = [course_id for course_id in course_ids if plans[course_id].must_ask]

        answer = await self._ask(to_ask) if to_ask else _Answer({}, {}, None)
        listed = list(answer.quizzes)
        updated = await gather_or_cancel(
            *[
                self._update_note(
                    id_, notes[id_], plans[id_], answer, visible_ids_of_courses[id_], is_wanted_in_course[id_]
                )
                for id_ in listed
            ]
        )
        rules_of_listed = dict(zip(listed, updated, strict=True))
        result = {}
        for course_id in course_ids:
            note, plan = notes[course_id], plans[course_id]
            if course_id in answer.quizzes:
                quizzes = answer.quizzes[course_id]
                rules = rules_of_listed[course_id]
            elif note:
                quizzes = _get_quizzes_that_are_not_gone(note, visible_ids_of_courses[course_id])
                rules = plan.rules
            else:
                continue
            trusted_rules = rules if plan.can_use_rules else {}
            logged = find_quizzes_that_can_log(quizzes, trusted_rules)
            result[course_id] = QuizzesOfCourse(quizzes, [quiz['name'] for quiz in logged])
        return result

    async def _plan(
        self,
        course_id: int,
        note: dict | None,
        visible_ids: Collection[int],
        ask_for_all: bool,
        is_wanted: Callable[[int], bool],
    ) -> _Plan:
        must_ask = ask_for_all or self.moodle_version < FIRST_VERSION_WITH_UPDATES
        return _Plan(must_ask or await self._must_ask(course_id, note, visible_ids, is_wanted), {}, can_use_rules=False)

    async def _plan_with_rules(
        self,
        course_id: int,
        note: dict | None,
        visible_ids: Collection[int],
        ask_for_all: bool,
        is_wanted: Callable[[int], bool],
    ) -> _Plan:
        if note is None or self.moodle_version < FIRST_VERSION_WITH_UPDATES:
            return await self._plan(course_id, note, visible_ids, ask_for_all, is_wanted)
        if not note:
            return _Plan(True, {}, can_use_rules=True)

        rules = rules_from_note(note)
        noted_until = note['includes_changes_until']
        since_of_quiz = {
            module_id: min(noted_until, rules[module_id].includes_changes_until) if module_id in rules else noted_until
            for module_id in (quiz['coursemodule'] for quiz in note['quizzes'])
        }
        updates = await self._fetch_updates(course_id, since_of_quiz)
        changed = _find_changed_in_the_list(updates)
        is_changed = bool(changed) or set(note['visible_ids']) != set(visible_ids)
        rules = {
            module_id: found
            for module_id, found in rules.items()
            if module_id not in changed and not found.can_be_asked_again(updates.server_time, is_changed)
        }
        must_ask = ask_for_all or is_changed
        if updates.unknown:
            return _Plan(must_ask, rules, can_use_rules=False)
        if ask_for_all:
            # A full sync looks at everything again that logs nothing. A failed question can have logged something.
            rules = {
                module_id: found
                for module_id, found in rules.items()
                if found.is_for_the_exam_browser or found.failed_at is not None
            }
        elif not must_ask:
            quizzes = note['quizzes']
            known = rules
            rules = await ask_for_missing_rules(
                self.client, quizzes, is_wanted, known, noted_until, updates.server_time
            )
            must_ask = not find_quizzes_that_can_log(quizzes, rules) or any(
                found.can_open_until(updates.server_time) for found in rules.values()
            )
            if not must_ask and rules != known:
                await self.notes.save_note(course_id, NAME_OF_NOTE, {**note, 'rules': rules_to_note(rules)})
        return _Plan(must_ask, rules, can_use_rules=True)

    async def _update_note(
        self,
        course_id: int,
        old_note: dict | None,
        plan: _Plan,
        answer: _Answer,
        visible_ids: Collection[int],
        is_wanted: Callable[[int], bool],
    ) -> Mapping[int, RulesOfQuiz]:
        "Saves the rules without waiting for other courses. After a stop, they would be asked again and log more."
        quizzes = answer.quizzes[course_id]
        rules = plan.rules
        if any(is_wanted(quiz['coursemodule']) for quiz in quizzes):
            rules = await self._update_rules(quizzes, plan, answer, is_wanted)
        await self._save_note(course_id, old_note, quizzes, visible_ids, answer.server_time, rules)
        return rules

    async def _update_rules(
        self, quizzes: list[dict], plan: _Plan, answer: _Answer, is_wanted: Callable[[int], bool]
    ) -> Mapping[int, RulesOfQuiz]:
        rules = plan.rules
        if plan.can_use_rules:
            until = includes_changes_until(answer.server_time)
            rules = await ask_for_missing_rules(self.client, quizzes, is_wanted, rules, until, answer.server_time)
        return {
            module_id: found._replace(opens_at=_get_future_opening(module_id, answer))
            for module_id, found in rules.items()
        }

    async def _load_note(self, course_id: int) -> dict | None:
        "@return: Empty if nothing usable is noted, so that the course is asked. None if the database can not be read"
        note = await self.notes.load_note(course_id, NAME_OF_NOTE)
        return note if note is None or _is_usable(note) else {}

    async def _save_note(
        self,
        course_id: int,
        old_note: dict | None,
        quizzes: list[dict],
        visible_ids: Collection[int],
        server_time: int | None,
        rules: Mapping[int, RulesOfQuiz],
    ) -> None:
        if old_note is None:
            return
        if blocked_quizzes(quizzes):
            # Without a quiz that Moodle left out, so that the next sync asks for it again
            listed_ids = {quiz['coursemodule'] for quiz in quizzes}.intersection(visible_ids)
            note = {
                'quizzes': quizzes,
                'visible_ids': sorted(listed_ids),
                'includes_changes_until': includes_changes_until(server_time),
            }
            if rules:
                note['rules'] = rules_to_note(rules)
            await self.notes.save_note(course_id, NAME_OF_NOTE, note)
        elif old_note:
            await self.notes.save_note(course_id, NAME_OF_NOTE, {})

    async def _must_ask(
        self,
        course_id: int,
        note: dict | None,
        visible_ids: Collection[int],
        is_wanted: Callable[[int], bool],
    ) -> bool:
        if note is None:
            return False
        if not note or set(filter(is_wanted, note['visible_ids'])) != set(filter(is_wanted, visible_ids)):
            return True
        module_ids = filter(is_wanted, (quiz['coursemodule'] for quiz in note['quizzes']))
        since_of_quiz = dict.fromkeys(module_ids, note['includes_changes_until'])
        return bool(_find_changed_in_the_list(await self._fetch_updates(course_id, since_of_quiz)))

    async def _fetch_updates(self, course_id: int, since_of_quiz: Mapping[int, int]) -> ActivityUpdates:
        updates = await fetch_activity_updates(self.client, self.moodle_version, course_id, since_of_quiz)
        if updates.unknown:
            logging.info(
                'Moodle does not say whether these quizzes of course %d changed: %s. Their last known introduction is'
                ' used. A full sync reads it again.',
                course_id,
                ', '.join(map(str, sorted(updates.unknown))),
            )
        return updates

    async def _ask(self, course_ids: list[int]) -> _Answer:
        data = {'courseids': {str(position): course_id for position, course_id in enumerate(course_ids)}}
        try:
            answer, server_time = await self.client.async_post_with_server_time(LIST_FUNCTION, data)
            if not isinstance(answer, dict):
                raise RequestRejectedError(f'Moodle answered {LIST_FUNCTION} with something else than an object.')
            quizzes = get_objects(censor_nested(answer, censor_registered), 'quizzes')
        except RequestRejectedError as err:
            logging.warning('Moodle refuses the list of quizzes, so their last known state is kept: %s', err)
            return _Answer({}, {}, None)

        result = {}
        for course_id in course_ids:
            try:
                result[course_id] = [_select_quiz(quiz) for quiz in quizzes if quiz.get('course') == course_id]
            except RequestRejectedError as err:
                logging.warning('The quizzes of course %d can not be read: %s', course_id, err)
        opening_times = {
            quiz['coursemodule']: quiz.get('timeopen') for quiz in quizzes if isinstance(quiz.get('coursemodule'), int)
        }
        return _Answer(result, opening_times, server_time)


def _can_have_wanted_quiz(note: dict | None, visible_ids: Collection[int], is_wanted: Callable[[int], bool]) -> bool:
    "Nothing is noted of a new course, so it can also have a quiz that the course page does not show."
    return not note or any(map(is_wanted, {*visible_ids, *(quiz['coursemodule'] for quiz in note['quizzes'])}))


def _find_changed_in_the_list(updates: ActivityUpdates) -> set[int]:
    return {module_id for module_id, areas in updates.changed_areas.items() if areas & AREAS_OF_THE_LIST}


def _get_future_opening(module_id: int, answer: _Answer) -> int:
    "@return: 0 if there is none, or if the server does not say its time"
    time = answer.opening_times.get(module_id)
    is_in_the_future = type(time) is int and answer.server_time is not None and time > answer.server_time
    return time if is_in_the_future else 0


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
