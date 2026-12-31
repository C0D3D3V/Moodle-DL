import logging
import re
from collections.abc import Callable
from functools import partial

from moodle_dl.config import ConfigHelper
from moodle_dl.http_connections import gather_or_cancel
from moodle_dl.moodle.answer_fields import (
    get_number,
    get_object,
    get_objects,
    get_text,
    select_files,
)
from moodle_dl.moodle.mods.common import MoodleMod
from moodle_dl.moodle.moodle_constants import moodle_html_footer, moodle_html_header
from moodle_dl.moodle.remembered_answers import ActivityNotReadError
from moodle_dl.types import Course, File

# From validate_attempt() in mod/lesson/classes/external.php, Moodle v4.5.0
NEVER_STARTED = 'cannotfindtimer'

# LESSON_PAGE_ENDOFBRANCH, LESSON_PAGE_CLUSTER and LESSON_PAGE_ENDOFCLUSTER in mod/lesson/pagetypes, Moodle v4.5.0.
# They have no content of their own. Moodle shows another page instead, which can be one the student has not reached.
STRUCTURAL_PAGE_TYPES = (21, 30, 31)
# Short answer, true or false, multiple choice, matching, numerical, essay and content. Moodle shows exactly the page
# that was asked for.
PAGE_TYPES_WITH_CONTENT = (1, 2, 3, 5, 8, 10, 20)
# Of more attempts, the last ones count.
MAX_ATTEMPTS_TO_ASK_FOR = 100

PAGE_FIELDS = ('id', 'lessonid', 'qtype', 'timemodified', 'timecreated')


def _is_from_attempt(file: File) -> bool:
    return file.content_type in ('html', 'lesson_file') or (
        file.content_type == 'description' and file.content_filename == 'grade'
    )


class LessonMod(MoodleMod):
    MOD_NAME = 'lesson'
    MOD_PLURAL_NAME = 'lessons'
    MOD_MIN_VERSION = 2017051500  # 3.3
    LOGS_VIEW_IF_READ_AGAIN = 'lessons'

    # The changes that matter for the content of a page, see lesson_check_updates_since() in mod/lesson/lib.php (v4.5.0)
    PAGE_AREAS = ('pages', 'answers')

    def is_switched_on(self) -> bool:
        return self.config.get_download_lessons()

    @classmethod
    def download_condition(cls, config: ConfigHelper, file: File) -> bool:
        return config.get_download_lessons() or (not (file.module_modname.endswith(cls.MOD_NAME) and file.deleted))

    @classmethod
    def is_switched_off(cls, config: ConfigHelper, stored_file: File) -> bool:
        is_of_a_lesson = cls._is_from_this_activity(stored_file)
        return not config.get_download_lessons() and is_of_a_lesson and _is_from_attempt(stored_file)

    async def real_fetch_mod_entries(
        self, courses: list[Course], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:
        lessons = (
            await self.client.async_post(
                'mod_lesson_get_lessons_by_courses', self.get_data_for_mod_entries_endpoint(courses)
            )
        ).get('lessons', [])

        result = {}
        for lesson in lessons:
            course_id = lesson.get('course', 0)
            lesson_files = lesson.get('introfiles', [])
            lesson_files += lesson.get('mediafiles', [])
            self.set_props_of_files(lesson_files, type='lesson_introfile')

            lesson_intro = lesson.get('intro', '')
            if lesson_intro != '':
                lesson_files.append(
                    {
                        'filename': 'Lesson intro',
                        'filepath': '/',
                        'description': lesson_intro,
                        'type': 'description',
                    }
                )

            module = {
                'id': lesson.get('id', 0),
                'module_id': lesson.get('coursemodule', 0),
                'name': lesson.get('name', 'unnamed lesson'),
                'files': lesson_files,
            }
            if 'intro' not in lesson:
                # Moodle leaves it out, also its files, while the lesson is closed or needs a password
                self.add_unread_part(module, lambda file: not _is_from_attempt(file))
            self.add_module(result, course_id, lesson.get('coursemodule', 0), module)

        await self.add_lessons_files(result)
        return result

    async def add_lessons_files(self, lessons: dict[int, dict[int, dict]]):
        """
        Fetches for the lessons list the lessons files
        @param lessons: Dictionary of all lessons, indexed by courses, then module id
        """
        if not self.config.get_download_lessons():
            return

        if self.version < 2017051500:  # 3.3
            return

        await self.remembered_answers.fetch_changes(lessons, self.PAGE_AREAS)
        await self.run_async_load_function_on_mod_entries(lessons, self.load_lesson_files)

        skipped_pages = {
            f'{lesson.get("name", "")} ({lesson["skipped_pages"]})'
            for modules in lessons.values()
            for lesson in modules.values()
            if lesson.get('skipped_pages')
        }
        if skipped_pages:
            logging.info(
                'Pages you have not reached yet are not downloaded in these lessons (number of pages): %s.'
                ' Set download_all_lesson_pages to true to download them too. Teachers then see views of these pages.',
                ', '.join(sorted(skipped_pages)),
            )

    async def load_lesson_files(self, lesson: dict):
        # load only the last attempt
        # TODO: We could load all attempts, if needed
        lesson_id = lesson.get('id', 0)
        data = {'lessonid': lesson_id, 'userid': self.user_id, 'lessonattempt': 0}
        try:
            # Logs no view, so it can be asked on every sync
            user_attempt, _ = await self.remembered_answers.fetch(
                lesson['module_id'],
                lesson.get('name', ''),
                'mod_lesson_get_user_attempt',
                data,
                select=self._select_attempt,
                can_change_unreported=lambda _attempt: True,
            )
        except ActivityNotReadError as err:
            logging.debug("No access rights for lesson %d: %s", lesson_id, err)
            self.add_unread_part(lesson, _is_from_attempt)
            return
        reached_page_ids = None
        if not self.config.get_download_all_lesson_pages():
            reached_page_ids = await self._fetch_reached_page_ids(lesson)
        lesson['files'] += await self._get_files_of_attempt(user_attempt, lesson, reached_page_ids)

    async def _fetch_reached_page_ids(self, lesson: dict) -> set[int]:
        """
        The pages Moodle recorded in any attempt: answered questions, content pages that were left through a button, and
        the page Moodle opened then. Not recorded are the first page until it is left, and the page after a question.
        All attempts are asked for on every sync, because a teacher can delete one, which changes the numbers of the
        others. None of the calls logs a view.
        """
        try:
            access = await self._fetch_progress(
                lesson,
                'mod_lesson_get_lesson_access_information',
                {'lessonid': lesson['id']},
                lambda answer: {'attemptscount': int(get_number(answer, 'attemptscount') or 0)},
            )
            current_attempt = access['attemptscount']
            pages_of_attempts = await gather_or_cancel(
                *[
                    self._fetch_reached_page_ids_of_attempt(lesson, attempt)
                    for attempt in range(max(0, current_attempt + 1 - MAX_ATTEMPTS_TO_ASK_FOR), current_attempt + 1)
                ]
            )
            return set().union(*pages_of_attempts)
        except ActivityNotReadError as err:
            logging.info(
                'Moodle does not say which pages of the lesson "%s" you have reached, so no new page is read: %s',
                lesson.get('name', ''),
                err,
            )
            return set()

    async def _fetch_reached_page_ids_of_attempt(self, lesson: dict, attempt: int) -> set[int]:
        questions = await self._fetch_progress(
            lesson,
            'mod_lesson_get_questions_attempts',
            {'lessonid': lesson['id'], 'attempt': attempt, 'userid': self.user_id},
            lambda answer: {
                'attempts': [{'pageid': get_number(entry, 'pageid')} for entry in get_objects(answer, 'attempts')]
            },
        )
        content_pages = await self._fetch_progress(
            lesson,
            'mod_lesson_get_content_pages_viewed',
            {'lessonid': lesson['id'], 'lessonattempt': attempt, 'userid': self.user_id},
            lambda answer: {
                'pages': [
                    {key: get_number(entry, key) for key in ('pageid', 'nextpageid')}
                    for entry in get_objects(answer, 'pages')
                ]
            },
        )
        return {
            *(entry['pageid'] for entry in questions['attempts']),
            *(page_id for entry in content_pages['pages'] for page_id in entry.values()),
        }

    async def _fetch_progress(self, lesson: dict, function: str, data: dict, select: Callable[[dict], dict]) -> dict:
        selection, _ = await self.remembered_answers.fetch(
            lesson['module_id'],
            lesson.get('name', ''),
            function,
            data,
            select=select,
            can_change_unreported=lambda _progress: True,
        )
        return selection

    @staticmethod
    def _select_attempt(answer: dict) -> dict:
        pages = [get_object(answer_page, 'page') for answer_page in get_objects(answer, 'answerpages')]
        user_stats = get_object(answer, 'userstats')
        grade_info = get_object(user_stats, 'gradeinfo')
        return {
            'answerpages': [
                {'page': {key: get_number(page, key) for key in PAGE_FIELDS}}
                for page in pages
                if get_number(page, 'id') is not None
            ],
            'userstats': {
                'completed': get_number(user_stats, 'completed'),
                'gradeinfo': {key: get_number(grade_info, key) for key in ('earned', 'total')},
            },
        }

    # Another selection makes all remembered pages unusable, and those that are not reached are not fetched again.
    @staticmethod
    def _select_page(answer: dict) -> dict:
        page = get_object(answer, 'page')
        return {
            'page': {key: get_number(page, key) for key in ('id', 'timemodified', 'timecreated')},
            'contentfiles': select_files(answer, 'contentfiles'),
            'pagecontent': (get_text(answer, 'pagecontent') or '').split('<script>')[0],
        }

    @staticmethod
    def _version_of(page: dict) -> int:
        return page['timemodified'] or page['timecreated'] or 0

    async def load_attempt_page(
        self, lesson: dict, reached_page_ids: set[int] | None, attempt_page: dict
    ) -> list[dict]:
        """
        Load files and content of an answer page in an attempt
        @param reached_page_ids: The pages that may be read, None for all. Of others, only a remembered answer is used.
        """
        page = attempt_page['page']
        is_reached = reached_page_ids is None or (
            page['id'] in reached_page_ids and page['qtype'] in PAGE_TYPES_WITH_CONTENT
        )
        data = {'lessonid': page['lessonid'] or 0, 'pageid': page['id'], 'returncontents': 1}
        current_version = self._version_of(page)
        try:
            # Logs a view of the page
            page_result, is_up_to_date = await self.remembered_answers.fetch(
                lesson['module_id'],
                lesson.get('name', ''),
                'mod_lesson_get_page_data',
                data,
                select=self._select_page,
                only_remembered=not is_reached,
            )
        except ActivityNotReadError as err:
            logging.debug("No access rights for lesson attempt page %d: %s", page['id'], err)
            if err.error_code == NEVER_STARTED:
                is_reached = False
            # Without content of its own, nothing is missing
            is_left_out_without_loss = page['qtype'] in STRUCTURAL_PAGE_TYPES and not is_reached
            address_of_page_files = f'/mod_lesson/page_contents/{page["id"]}/'
            self.add_unread_part(
                lesson,
                lambda file: (
                    (file.content_type == 'html' and not is_left_out_without_loss)
                    or (file.content_type == 'lesson_file' and address_of_page_files in file.content_fileurl)
                ),
            )
            return [
                {
                    '_is_page_content': True,
                    'content': '',
                    'page_id': page['id'],
                    'is_missing': True,
                    'is_up_to_date': is_left_out_without_loss,
                    'is_reached': is_reached,
                    'created': page['timecreated'] or 0,
                    'version': current_version,
                }
            ]

        version = current_version
        if not is_up_to_date:
            # For a cluster Moodle returned one of its questions instead of the page, so the version is unknown.
            read_page = page_result['page']
            version = self._version_of(read_page) if read_page['id'] == page['id'] else 0
        page_files = page_result['contentfiles']
        self.set_props_of_files(page_files, type='lesson_file')
        page_files.append(
            {
                '_is_page_content': True,
                'content': page_result['pagecontent'],
                'page_id': page['id'],
                'is_missing': False,
                'is_up_to_date': is_up_to_date,
                'is_reached': is_reached,
                'created': page['timecreated'] or 0,
                'version': version,
            }
        )
        return page_files

    async def _get_files_of_attempt(self, attempt: dict, lesson: dict, reached_page_ids: set[int] | None) -> list[dict]:
        result = []
        attempt_pages_and_files = await self.run_async_collect_function_on_list(
            attempt['answerpages'],
            partial(self.load_attempt_page, lesson, reached_page_ids),
            'attempt page',
            {'collect_id': 'page.id', 'collect_name': 'page.lessonid'},
        )
        pages = [page for page in attempt_pages_and_files if page.get('_is_page_content', False)]
        refused_pages = [page for page in pages if page['is_missing'] and page['is_reached']]
        omitted_pages = [
            page for page in pages if page['is_missing'] and not page['is_reached'] and not page['is_up_to_date']
        ]
        if reached_page_ids:
            lesson['skipped_pages'] = len(omitted_pages)
        if refused_pages:
            logging.info(
                'Moodle does not show %d of %d pages of the lesson "%s"',
                len(refused_pages),
                len(pages),
                lesson.get('name', ''),
            )
        completed = attempt['userstats']['completed'] or 0
        # The version of a structural page counts also if it is left out, as in the files of older versions
        content_modified = max(
            [completed, *(page['version'] for page in pages if page['is_up_to_date'] or not page['is_missing'])]
        )
        is_complete = all(page['is_up_to_date'] for page in pages)
        parts_of_incomplete_lesson = [
            f'{page["page_id"]}' if page['is_up_to_date'] else f'{page["page_id"]} (old)'
            for page in pages
            if not page['is_missing']
        ]

        # Create grade file
        grade = attempt['userstats']['gradeinfo']['earned']
        grade_total = attempt['userstats']['gradeinfo']['total']
        if grade is not None and grade_total is not None:
            result.append(
                {
                    'filename': 'grade',
                    'filepath': '/',
                    'timemodified': completed,
                    'ignores_time': True,
                    'description': str(grade) + ' / ' + str(grade_total),
                    'type': 'description',
                }
            )

        # build lesson HTML and add unique files
        lesson_html = moodle_html_header
        lesson_is_empty = True
        for page_or_file in attempt_pages_and_files:
            if page_or_file.get('_is_page_content', False):
                page_content = page_or_file.get('content', '')
                if page_content != '':
                    lesson_is_empty = False
                lesson_html += page_content + '\n'
            else:
                new_page_file = True
                clean_file_url = re.sub(r"\/page_contents\/\d+\/", "/", page_or_file.get('fileurl', ''))
                page_or_file['_clean_file_url'] = clean_file_url
                for attempt_file in result:
                    if attempt_file.get('_clean_file_url', '') == clean_file_url:
                        # sometimes the teacher adds the same file for multiple answer pages with a
                        # different timestamp
                        if (attempt_file.get('filesize', 0) == page_or_file.get('filesize', 0)) and (
                            attempt_file.get('filename', '') == page_or_file.get('filename', '')
                        ):
                            new_page_file = False
                            break
                if new_page_file:
                    result.append(page_or_file)

        # The generation code for the original review page is here:
        # https://github.com/moodle/moodle/blob/511a87f5fc357f18a4c53911f6e6c7f7b526246e/mod/lesson/report.php#L278-L366
        if not lesson_is_empty:
            lesson_html += moodle_html_footer
            result.append(
                {
                    'filename': self.naming.to_valid_name(lesson.get('name', ''), is_file=False),
                    'filepath': '/',
                    'timemodified': content_modified,
                    'html': lesson_html,
                    'hash_input': '' if is_complete else '\n'.join(parts_of_incomplete_lesson),
                    'oldest_omitted_part': min((page['created'] for page in omitted_pages), default=None),
                    'type': 'html',
                    'no_search_for_urls': True,
                }
            )

        return result
