import asyncio
import logging
import re
from dataclasses import dataclass
from functools import partial

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.activity_updates import FIRST_VERSION_WITH_UPDATES
from moodle_dl.moodle.answer_fields import get_objects, select_files
from moodle_dl.moodle.mods.common import MoodleMod, path_starts_with
from moodle_dl.moodle.offline_page import OfflineHtml, list_files
from moodle_dl.moodle.open_attempts import OPEN_STATE, AttemptNotReadError, OpenAttemptReader
from moodle_dl.moodle.pluginfile import build_download_url
from moodle_dl.moodle.quiz_list import QuizList, QuizzesOfCourse
from moodle_dl.moodle.quiz_review import (
    SavedQuestion,
    build_attempt_page,
    build_overall_feedback,
    build_question,
    describe_parts,
    find_shown_parts,
    has_all_parts,
)
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.types import SECTION_ID_OFF_COURSE_PAGE, Course, File

_STATES_WITH_REVIEW = ('finished', 'abandoned')


@dataclass(frozen=True)
class _Review:
    "An answer of Moodle about an attempt"

    # Each with the files that the student handed in
    questions: list[tuple[SavedQuestion, list[dict]]]
    overall_feedback: OfflineHtml
    shown_parts: frozenset[str]


class QuizMod(MoodleMod):
    MOD_NAME = 'quiz'
    MOD_PLURAL_NAME = 'quizzes'
    MOD_MIN_VERSION = 2016052300  # 3.1
    READ_AFTER_CHANGE = 'introductions of quizzes'

    def is_switched_on(self) -> bool:
        return self.version >= FIRST_VERSION_WITH_UPDATES

    @classmethod
    def download_condition(cls, config: ConfigHelper, file: File) -> bool:
        return config.get_download_quizzes() or (not (file.module_modname.endswith(cls.MOD_NAME) and file.deleted))

    @classmethod
    def is_switched_off(cls, config: ConfigHelper, stored_file: File) -> bool:
        return (
            not config.get_download_quizzes()
            and cls._is_from_this_activity(stored_file)
            and _is_from_attempt(stored_file)
        )

    @classmethod
    def is_page_of_open_attempt(cls, stored_file: File) -> bool:
        found = _find_attempt_and_state(stored_file)
        return cls._is_from_this_activity(stored_file) and found is not None and found[1] == OPEN_STATE

    async def real_fetch_mod_entries(
        self, courses: list[Course], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:
        # Moodle can log an entry for the list, so a course where nothing can be wanted is left out.
        on_course_pages = {
            course.id: _find_visible_quizzes(core_contents.get(course.id, []))
            for course in courses
            if self._page_allows_wanted_quiz(course.id, core_contents.get(course.id, []))
        }
        courses_with_open_attempts = {
            course_id for course_id in on_course_pages if self.config.should_download_open_quiz_attempts_of(course_id)
        }
        quizzes_of_courses = await QuizList(self.client, self.version, self.remembered_answers).fetch(
            {course_id: modules.keys() for course_id, modules in on_course_pages.items()},
            ask_for_all=self.is_full_sync,
            courses_with_open_attempts=courses_with_open_attempts,
            is_quiz_wanted=self.wanted_activities.is_wanted,
        )

        result = {}
        for course_id, visible_quizzes in on_course_pages.items():
            listed = quizzes_of_courses.get(course_id, QuizzesOfCourse([], []))
            wants_open_attempts = course_id in courses_with_open_attempts and any(
                self.wanted_activities.is_wanted(course_id, quiz['coursemodule']) for quiz in listed.quizzes
            )
            # Reading an open attempt needs the current list.
            reads_open_attempts = wants_open_attempts and not listed.names_of_logged
            if wants_open_attempts and listed.names_of_logged:
                logging.info(
                    'Open quiz attempts of course %d are left out, because Moodle could log a refused access to these'
                    ' quizzes: %s',
                    course_id,
                    ', '.join(map(repr, listed.names_of_logged)),
                )
            for quiz in listed.quizzes:
                self.add_module(
                    result,
                    course_id,
                    quiz['coursemodule'],
                    {
                        'id': quiz['id'],
                        'name': quiz['name'],
                        'files': self._get_files_of_introduction(quiz),
                        'course_id': course_id,
                        'reads_open_attempts': reads_open_attempts,
                    },
                )
            for module_id in visible_quizzes.keys() - result.get(course_id, {}).keys():
                module = visible_quizzes[module_id]
                quiz = {'id': module.get('instance', 0), 'name': module.get('name', ''), 'files': []}
                self.add_unread_part(quiz, _is_not_from_attempt)
                self.add_module(result, course_id, module_id, quiz)

        await self.add_quizzes_files(self.select_wanted(result))
        for course_id in on_course_pages.keys() - quizzes_of_courses.keys():
            quizzes_off_course_page = {'files': []}
            self.add_unread_part(quizzes_off_course_page, _is_off_course_page)
            result.setdefault(course_id, {})[None] = quizzes_off_course_page
        return result

    def _page_allows_wanted_quiz(self, course_id: int, sections: list[dict]) -> bool:
        return self.wanted_activities.are_wanted_off_course_page(course_id) or any(
            self.wanted_activities.is_wanted(course_id, module['id']) for module in self.find_modules(sections)
        )

    def _get_files_of_introduction(self, quiz: dict) -> list[dict]:
        files = [dict(file) for file in quiz['introfiles']]
        self.set_props_of_files(files, type='quiz_introfile')
        if quiz['intro'] != '':
            files.append(
                {'filename': 'Quiz intro', 'filepath': '/', 'description': quiz['intro'], 'type': 'description'}
            )
        return files

    async def add_quizzes_files(self, quizzes: dict[int, dict[int, dict]]):
        """
        Fetches for the quizzes list the quizzes files
        @param quizzes: Dictionary of all quizzes, indexed by courses, then module id
        """
        if not self.config.get_download_quizzes():
            return

        if self.version < 2016052300:  # 3.1
            return

        await self.run_async_load_function_on_mod_entries(quizzes, self.load_quiz_files)

    async def load_quiz_files(self, quiz: dict):
        data = {'quizid': quiz.get('id', 0), 'userid': self.user_id, 'status': 'all'}
        quiz_name = quiz.get('name', '')
        try:
            attempts = get_objects(await self.client.async_post(self._get_list_function(), data), 'attempts')
        except RequestRejectedError as err:
            logging.warning('The attempts of the quiz %r can not be read: %s', quiz_name, err)
            self.add_unread_part(quiz, _is_from_attempt)
            return
        for attempt in attempts:
            attempt['_quiz_name'] = quiz_name

        quiz['files'] += await self.run_async_collect_function_on_list(
            attempts,
            partial(self.load_files_of_attempt, quiz),
            'attempt',
            {'collect_id': 'id', 'collect_name': '_quiz_name'},
        )

    def _get_list_function(self) -> str:
        # Since Moodle 5.0. The other one is deprecated there.
        function = 'mod_quiz_get_user_quiz_attempts'
        return function if self.client.offers(function) else 'mod_quiz_get_user_attempts'

    async def _fetch_attempt(self, quiz: dict, attempt_id: int, state: str) -> dict:
        "@raise AttemptNotReadError: Its state or its end does not allow it, or the user does not want it"
        if state in _STATES_WITH_REVIEW:
            return await self.client.async_post('mod_quiz_get_attempt_review', {'attemptid': attempt_id})
        # Only through OpenAttemptReader: the call for such an attempt can hand it in.
        if state == OPEN_STATE and quiz.get('reads_open_attempts', False):
            reader = OpenAttemptReader(self.client, self.user_id, self._get_list_function())
            return await reader.fetch(quiz['course_id'], quiz['id'], attempt_id)
        reason = 'open attempts are not read in this course' if state == OPEN_STATE else f'its state is {state}'
        raise AttemptNotReadError(reason)

    async def load_files_of_attempt(self, quiz: dict, attempt: dict) -> list[dict]:
        attempt_id = attempt.get('id', 0)
        attempt_state = attempt.get('state', 'unknown')
        quiz_name = attempt.get('_quiz_name', '')

        try:
            answer = await self._fetch_attempt(quiz, attempt_id, attempt_state)
            if not isinstance(answer, dict):
                raise RequestRejectedError('Moodle answered with something else than an object.')
            review = await asyncio.to_thread(self._parse_review, answer)
        except AttemptNotReadError as err:
            level = logging.INFO if quiz.get('reads_open_attempts', False) else logging.DEBUG
            logging.log(level, 'Attempt %s of the quiz %r is not read now: %s', attempt_id, quiz_name, err)
            self.add_unread_part(quiz, partial(_can_be_from_attempt, attempt_id))
            return []
        except RequestRejectedError as err:
            contains = partial(_can_be_from_attempt, attempt_id)
            self.add_refused_part(quiz, err, contains)
            # Many reviews open only after the quiz is closed. Until then, what was saved of the open attempt stays.
            self.add_unread_part(quiz, contains, only_if_stored=partial(_can_be_page_of_open_attempt, attempt_id))
            return []

        # A teacher can hide the feedback again. The page that shows its pictures stays then.
        self.add_unread_part(quiz, partial(_is_picture_of_attempt, attempt_id))

        result = []
        for question, answer_files in review.questions:
            folder = f'{_get_folder(attempt_id)}question {question.number}/'
            for file in answer_files:
                # Moodle gives the address for a browser, which refuses the token.
                address = file.get('fileurl', '')
                file['fileurl'] = build_download_url(self.client.moodle_url, address) or address
            self.set_props_of_files(answer_files, type='quiz_file')
            self.set_base_file_path_of_files(answer_files, folder)
            result += [*answer_files, *list_files(question.content.file_urls, answer_files, folder, 'quiz_file')]
        result += list_files(review.overall_feedback.file_urls, result, _get_folder(attempt_id), 'quiz_file')

        title = f'{quiz_name} (attempt {attempt_id} {attempt_state})'
        result.append(
            {
                'filename': self._build_page_name(quiz_name, attempt_id, attempt_state),
                # The name changes with the state, also back if a teacher opens an attempt again.
                'former_filenames': [
                    self._build_page_name(quiz_name, attempt_id, state)
                    for state in (OPEN_STATE, *_STATES_WITH_REVIEW)
                    if state != attempt_state
                ],
                'filepath': '/',
                'timemodified': attempt.get('timemodified', 0),
                'html': build_attempt_page(
                    title, [question for question, _ in review.questions], review.overall_feedback
                ),
                'hash_input': describe_parts(review.shown_parts),
                'is_as_complete': partial(_is_as_complete, attempt_id, attempt_state, review.shown_parts),
                'type': 'html',
                'no_search_for_urls': True,
            }
        )

        return result

    def _parse_review(self, answer: dict) -> _Review:
        return _Review(
            questions=[
                (build_question(question, self.page_site), _select_files(question))
                for question in get_objects(answer, 'questions')
            ],
            overall_feedback=build_overall_feedback(answer, self.page_site),
            shown_parts=find_shown_parts(answer),
        )

    def _build_page_name(self, quiz_name: str, attempt_id: int, state: str) -> str:
        return self.naming.to_valid_name(f'{quiz_name} (attempt {attempt_id} {state})', is_file=False)


def _find_visible_quizzes(sections: list[dict]) -> dict[int, dict]:
    "@return: By course module id. The list of quizzes lacks those that the course page shows as not available."
    return {
        module.get('id', 0): module
        for module in QuizMod.find_modules(sections)
        if module.get('uservisible') is not False
    }


def _select_files(question: dict) -> list[dict]:
    return [file for area in get_objects(question, 'responsefileareas') for file in select_files(area, 'files')]


def _get_folder(attempt_id: int) -> str:
    # Without the state, so that the files stay in their place when the attempt is finished.
    return f'/attempt {attempt_id}/'


def _is_from_attempt(file: File) -> bool:
    return file.content_type in ('html', 'quiz_file')


def _is_off_course_page(file: File) -> bool:
    return file.section_id == SECTION_ID_OFF_COURSE_PAGE


def _is_not_from_attempt(file: File) -> bool:
    return not _is_from_attempt(file)


def _find_attempt_and_state(page: File) -> tuple[str, str] | None:
    "@return: None if it is no page of an attempt, or if its name is so long that this part was cut off"
    # A restricted name has underscores and no brackets.
    found = re.search(r'attempt[ _](\d+)[ _](\w+?)\)?$', page.content_filename)
    return (found[1], found[2]) if page.content_type == 'html' and found else None


def _is_picture_of_attempt(attempt_id: int, file: File) -> bool:
    "Not the files that the student handed in, like `question/response_attachments`. Moodle always lists them."
    is_file_of_attempt = file.content_type == 'quiz_file' and path_starts_with(_get_folder(attempt_id), file)
    return is_file_of_attempt and '/question/response_' not in file.content_fileurl


def _is_as_complete(attempt_id: int, state: str, shown_parts: frozenset[str], saved_page: File) -> bool:
    is_same_page = _find_attempt_and_state(saved_page) in (None, (str(attempt_id), state))
    return is_same_page and has_all_parts(saved_page.hash, shown_parts)


def _can_be_page_of_open_attempt(attempt_id: int, file: File) -> bool:
    return file.content_type == 'html' and _find_attempt_and_state(file) in (None, (str(attempt_id), OPEN_STATE))


def _can_be_from_attempt(attempt_id: int, file: File) -> bool:
    if file.content_type != 'html':
        return _is_from_attempt(file) and path_starts_with(_get_folder(attempt_id), file)
    # The state at the end can have changed.
    found = _find_attempt_and_state(file)
    return found is None or found[0] == str(attempt_id)
