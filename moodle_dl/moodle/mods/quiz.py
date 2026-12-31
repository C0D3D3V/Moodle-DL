import logging
import re
from functools import partial

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.answer_fields import MalformedAnswerError, get_objects, get_text, select_files
from moodle_dl.moodle.mods.common import MoodleMod, path_starts_with
from moodle_dl.moodle.moodle_constants import moodle_html_footer, moodle_html_header
from moodle_dl.moodle.pluginfile import build_download_url
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.types import Course, File

# Never read an open attempt: mod_quiz_get_attempt_summary hands it in if Moodle thinks that its time is over.
_STATES_WITH_REVIEW = ('finished', 'abandoned')


class QuizMod(MoodleMod):
    MOD_NAME = 'quiz'
    MOD_PLURAL_NAME = 'quizzes'
    MOD_MIN_VERSION = 2016052300  # 3.1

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

    async def real_fetch_mod_entries(
        self, courses: list[Course], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:
        quizzes = (
            await self.client.async_post(
                'mod_quiz_get_quizzes_by_courses', self.get_data_for_mod_entries_endpoint(courses)
            )
        ).get('quizzes', [])

        result = {}
        for quiz in quizzes:
            course_id = quiz.get('course', 0)

            quiz_files = quiz.get('introfiles', [])
            self.set_props_of_files(quiz_files, type='quiz_introfile')

            quiz_intro = quiz.get('intro', '')
            if quiz_intro != '':
                quiz_files.append(
                    {
                        'filename': 'Quiz intro',
                        'filepath': '/',
                        'description': quiz_intro,
                        'type': 'description',
                    }
                )

            self.add_module(
                result,
                course_id,
                quiz.get('coursemodule', 0),
                {
                    'id': quiz.get('id', 0),
                    'name': quiz.get('name', 'unnamed quiz'),
                    'files': quiz_files,
                },
            )

        await self.add_quizzes_files(result)
        return result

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
        # Since Moodle 5.0. The other one is deprecated there.
        function = 'mod_quiz_get_user_quiz_attempts'
        if not self.client.offers(function):
            function = 'mod_quiz_get_user_attempts'
        quiz_name = quiz.get('name', '')
        answer = await self.client.async_post(function, data)
        try:
            attempts = get_objects(answer, 'attempts')
        except MalformedAnswerError as err:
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

    async def load_files_of_attempt(self, quiz: dict, attempt: dict) -> list[dict]:
        result = []

        attempt_id = attempt.get('id', 0)
        attempt_state = attempt.get('state', 'unknown')
        quiz_name = attempt.get('_quiz_name', '')

        attempt_filename = self.naming.to_valid_name(
            f'{quiz_name} (attempt {attempt_id} {attempt_state})', is_file=False
        )

        if attempt_state not in _STATES_WITH_REVIEW:
            logging.debug('Attempt %s of the quiz %r is not read now: %s', attempt_id, quiz_name, attempt_state)
            self.add_unread_part(quiz, partial(_can_be_from_attempt, attempt_id))
            return result

        try:
            answer = await self.client.async_post('mod_quiz_get_attempt_review', {'attemptid': attempt_id})
            questions = [_select_question(question) for question in get_objects(answer, 'questions')]
        except RequestRejectedError as err:
            self.add_refused_part(quiz, err, partial(_can_be_from_attempt, attempt_id))
            return result

        # build quiz HTML
        quiz_html = moodle_html_header
        for question in questions:
            quiz_html += question['html'].split('<script>')[0] + '\n'

            answer_files = question['files']
            for file in answer_files:
                # Moodle gives the address for a browser, which refuses the token.
                address = file.get('fileurl', '')
                file['fileurl'] = build_download_url(self.client.moodle_url, address) or address
            self.set_props_of_files(answer_files, type='quiz_file')
            self.set_base_file_path_of_files(answer_files, f'{_get_folder(attempt_id)}question {question["number"]}/')
            result.extend(answer_files)

        quiz_html += moodle_html_footer
        result.append(
            {
                'filename': attempt_filename,
                'filepath': '/',
                'timemodified': attempt.get('timemodified', 0),
                'html': quiz_html,
                'type': 'html',
                'no_search_for_urls': True,
            }
        )

        return result


def _select_question(question: dict) -> dict:
    return {
        'html': get_text(question, 'html') or '',
        'number': _get_shown_number(question),
        'files': [file for area in get_objects(question, 'responsefileareas') for file in select_files(area, 'files')],
    }


def _get_shown_number(question: dict) -> str:
    "The number above the question. It can differ from the slot, and a teacher can choose it."
    number = question.get('questionnumber') or question.get('number') or question.get('slot', 0)
    return str(number).strip().replace('/', '_')


def _get_folder(attempt_id: int) -> str:
    # Without the state, so that the files stay in their place when the attempt is finished.
    return f'/attempt {attempt_id}/'


def _is_from_attempt(file: File) -> bool:
    return file.content_type in ('html', 'quiz_file')


def _can_be_from_attempt(attempt_id: int, file: File) -> bool:
    "A page with a shortened name does not tell its attempt."
    if file.content_type != 'html':
        return _is_from_attempt(file) and path_starts_with(_get_folder(attempt_id), file)
    # A restricted name has underscores and no brackets. The state at the end can have changed.
    name = re.search(r'attempt[ _](\d+)[ _]\w+\)?$', file.content_filename)
    return name is None or name[1] == str(attempt_id)
