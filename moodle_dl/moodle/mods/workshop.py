from functools import partial

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.mods.common import MoodleMod
from moodle_dl.moodle.pluginfile import EMBEDDED_FILE_TYPE
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.types import Course, File


class WorkshopMod(MoodleMod):
    MOD_NAME = 'workshop'
    MOD_PLURAL_NAME = 'workshops'
    MOD_MIN_VERSION = 2017111300  # 3.4

    ASSESSMENT_GRADE = 'Assessment grade'
    SUBMISSION_GRADE = 'Submission grade'
    FEEDBACK_FOR_AUTHOR = 'Feedback for the author'
    FEEDBACK_FOR_REVIEWER = 'Feedback for the reviewer'
    GRADES = (ASSESSMENT_GRADE, SUBMISSION_GRADE)
    FEEDBACK = (FEEDBACK_FOR_AUTHOR, FEEDBACK_FOR_REVIEWER)

    @classmethod
    def download_condition(cls, config: ConfigHelper, file: File) -> bool:
        return config.get_download_workshops() or (not (file.module_modname.endswith(cls.MOD_NAME) and file.deleted))

    @classmethod
    def is_switched_off(cls, config: ConfigHelper, stored_file: File) -> bool:
        return (
            not config.get_download_workshops()
            and cls._is_from_this_activity(stored_file)
            and cls._is_from_submission(stored_file)
        )

    @classmethod
    def _is_from_submission(cls, file: File) -> bool:
        return (
            # The files of an assessment have no type. They must not get one, because it is part of the keys in
            # always_skip_files.
            file.content_type in ('workshop_file', '')
            or file.content_filepath.startswith('/submissions ')
            or file.content_filename in cls.GRADES + cls.FEEDBACK
        )

    @classmethod
    def _can_be_from_assessment(cls, own_submissions: list[dict], file: File) -> bool:
        "Whether it can be from a feedback or a foreign submission"
        if _is_in_folder('/submissions ', file):
            return not any(_is_in_folder(_get_folder(submission), file) for submission in own_submissions)
        # Nothing tells whether a link or a picture is from a feedback or from the instructions.
        return file.content_type in ('', EMBEDDED_FILE_TYPE, 'description-url') or file.content_filename in cls.FEEDBACK

    async def real_fetch_mod_entries(
        self, courses: list[Course], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:
        workshops = (
            await self.client.async_post(
                'mod_workshop_get_workshops_by_courses', self.get_data_for_mod_entries_endpoint(courses)
            )
        ).get('workshops', [])

        result = {}
        for workshop in workshops:
            course_id = workshop.get('course', 0)
            workshop_files = workshop.get('introfiles', [])
            workshop_files += workshop.get('instructauthorsfiles', [])
            workshop_files += workshop.get('instructreviewersfiles', [])
            workshop_files += workshop.get('conclusionfiles', [])
            self.set_props_of_files(workshop_files, type='workshop_introfile')

            workshop_intro = workshop.get('intro', '')
            if workshop_intro != '':
                workshop_files.append(
                    {
                        'filename': 'Workshop intro',
                        'filepath': '/',
                        'description': workshop_intro,
                        'type': 'description',
                    }
                )

            workshop_instruct_authors = workshop.get('instructauthors', '')
            if workshop_instruct_authors != '':
                workshop_files.append(
                    {
                        'filename': 'Instructions for submission',
                        'filepath': '/',
                        'description': workshop_instruct_authors,
                        'type': 'description',
                    }
                )

            workshop_instruct_reviewers = workshop.get('instructreviewers', '')
            if workshop_instruct_reviewers != '':
                workshop_files.append(
                    {
                        'filename': 'Instructions for assessment',
                        'filepath': '/',
                        'description': workshop_instruct_reviewers,
                        'type': 'description',
                    }
                )

            workshop_conclusion = workshop.get('conclusion', '')
            if workshop_conclusion != '':
                workshop_files.append(
                    {
                        'filename': 'Conclusion',
                        'filepath': '/',
                        'description': workshop_conclusion,
                        'type': 'description',
                    }
                )

            self.add_module(
                result,
                course_id,
                workshop.get('coursemodule', 0),
                {
                    'id': workshop.get('id', 0),
                    'name': workshop.get('name', 'unnamed workshop'),
                    'files': workshop_files,
                },
            )

        await self.add_workshops_files(result)
        return result

    async def add_workshops_files(self, workshops: dict[int, dict[int, dict]]):
        """
        Fetches for the workshops list the forum posts
        @param workshops: Dictionary of all workshops, indexed by courses, then module id
        """
        if not self.config.get_download_workshops():
            return

        if self.version < 2017111300:  # 3.4
            return

        await self.run_async_load_function_on_mod_entries(workshops, self.load_workshop_files)

    async def load_workshop_files(self, workshop: dict):
        workshop_id = workshop.get('id', 0)
        data = {'workshopid': workshop_id, 'userid': self.user_id}

        try:
            submissions = (await self.client.async_post('mod_workshop_get_submissions', data)).get('submissions', [])
        except RequestRejectedError as err:
            # The id of the own submission is not known now.
            self.add_refused_part(workshop, err, partial(_is_in_folder, '/submissions '))
            submissions = []

        try:
            assessments = (await self.client.async_post('mod_workshop_get_reviewer_assessments', data)).get(
                'assessments', []
            )
        except RequestRejectedError as err:
            self.add_refused_part(workshop, err, partial(self._can_be_from_assessment, submissions))
            assessments = []
        submissions += await self.run_async_collect_function_on_list(
            assessments,
            partial(self.load_foreign_submission, workshop),
            'foreign submission',
            {'collect_id': 'submissionid', 'collect_name': 'title'},
        )

        try:
            grades = await self.client.async_post('mod_workshop_get_grades', data)
        except RequestRejectedError as err:
            self.add_refused_part(workshop, err, lambda file: file.content_filename in self.GRADES)
            grades = {}

        workshop_files = self._get_files_of_workshop(submissions, grades)
        workshop['files'] += workshop_files

    async def load_foreign_submission(self, workshop: dict, assessment: dict) -> dict:
        # assessment_id = assessment.get('id', 0)
        # assessment_reviewer_id = assessment.get('reviewerid', 0)

        assessment_files = assessment.get('feedbackcontentfiles', [])
        assessment_files += assessment.get('feedbackattachmentfiles', [])

        feedback_author = assessment.get('feedbackauthor', '')
        if feedback_author != '':
            assessment_files.append(
                {
                    'filename': self.FEEDBACK_FOR_AUTHOR,
                    'filepath': '/',
                    'description': feedback_author,
                    'type': 'description',
                }
            )

        feedback_reviewer = assessment.get('feedbackreviewer', '')
        if feedback_reviewer != '':
            assessment_files.append(
                {
                    'filename': self.FEEDBACK_FOR_REVIEWER,
                    'filepath': '/',
                    'description': feedback_reviewer,
                    'type': 'description',
                }
            )
        assessment_submission_id = assessment.get('submissionid', 0)
        # Get submissions of assessments
        data = {'submissionid': assessment_submission_id}
        try:
            submission = (await self.client.async_post('mod_workshop_get_submission', data)).get('submission', {})
        except RequestRejectedError as err:
            self.add_refused_part(workshop, err, partial(_is_in_folder, _get_folder({'id': assessment_submission_id})))
            submission = {}
        submission['files'] = assessment_files
        return submission

    def _get_files_of_workshop(self, submissions: list[dict], grades: dict) -> list:
        result = []

        # Grades
        assessment_long_str_grade = grades.get('assessmentlongstrgrade', '')
        if assessment_long_str_grade != '':
            result.append(
                {
                    'filename': self.ASSESSMENT_GRADE,
                    'filepath': '/',
                    'description': assessment_long_str_grade,
                    'type': 'description',
                }
            )

        submission_long_str_grade = grades.get('submissionlongstrgrade', '')
        if submission_long_str_grade != '':
            result.append(
                {
                    'filename': self.SUBMISSION_GRADE,
                    'filepath': '/',
                    'description': submission_long_str_grade,
                    'type': 'description',
                }
            )

        # Own and foreign submissions
        for submission in submissions:
            submission_content = submission.get('content', '')

            filepath = _get_folder(submission)

            submission_files = submission.get('contentfiles', [])
            submission_files += submission.get('attachmentfiles', [])
            self.set_props_of_files(submission_files, type='workshop_file')
            self.set_base_file_path_of_files(submission_files, filepath)

            submission_files += submission.get('files', [])  # Already pares files

            if submission_content != '':
                submission_files.append(
                    {
                        'filename': submission.get('title', 0),
                        'filepath': filepath,
                        'description': submission_content,
                        'timemodified': submission.get('timemodified', 0),
                        'type': 'description',
                    }
                )
            result += submission_files

        return result


def _get_folder(submission: dict) -> str:
    return f"/submissions {submission.get('id', 0)}/"


def _is_in_folder(beginning_of_path: str, file: File) -> bool:
    return file.content_filepath.startswith(beginning_of_path)
