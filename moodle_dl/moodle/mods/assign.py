import logging
from functools import partial

from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.answer_fields import (
    get_number,
    get_object,
    get_objects,
    get_text,
    select_files,
)
from moodle_dl.moodle.mods.common import MoodleMod
from moodle_dl.moodle.remembered_answers import ActivityNotReadError
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.types import Course, File
from moodle_dl.utils import PathTools as PT

# ASSIGN_GRADING_STATUS_NOT_GRADED and ASSIGN_MARKING_WORKFLOW_STATE_NOTMARKED, mod/assign/locallib.php, Moodle v4.5.0
STATES_WITHOUT_GRADE = (None, '', 'notgraded', 'notmarked')


def _is_in_folder(folder: str, file: File) -> bool:
    # On Windows, the path was stored with backslashes.
    return file.content_filepath.replace('\\', '/').startswith(folder)


class AssignMod(MoodleMod):
    MOD_NAME = 'assign'
    MOD_PLURAL_NAME = 'assignments'
    MOD_MIN_VERSION = 2012120300  # 2.4
    LOGS_VIEW_IF_READ_AGAIN = 'submissions'

    # The changes that matter for a submission, its feedback and its grade. The names come from
    # course_check_module_updates_since() in course/lib.php and assign_check_updates_since() in mod/assign/lib.php,
    # Moodle v4.5.0.
    SUBMISSION_AREAS = ('configuration', 'submissions', 'grades', 'gradeitems', 'outcomes')

    def is_switched_on(self) -> bool:
        return self.config.get_download_submissions()

    @classmethod
    def download_condition(cls, config: ConfigHelper, file: File) -> bool:
        # TODO: Add condition for assignments not only submissions
        return config.get_download_submissions() or (not (file.module_modname.endswith(cls.MOD_NAME) and file.deleted))

    @classmethod
    def is_switched_off(cls, config: ConfigHelper, stored_file: File) -> bool:
        # A file of the intro can lie in a folder with the same name.
        is_from_submission = stored_file.content_type != 'assign_file' and any(
            _is_in_folder(folder, stored_file) for folder in ('/submissions/', '/all_submissions/')
        )
        return not config.get_download_submissions() and cls._is_from_this_activity(stored_file) and is_from_submission

    async def real_fetch_mod_entries(
        self, courses: list[Course], core_contents: dict[int, list[dict]]
    ) -> dict[int, dict[int, dict]]:
        assign_courses = (
            await self.client.async_post('mod_assign_get_assignments', self.get_data_for_mod_entries_endpoint(courses))
        ).get('courses', [])

        result = {}
        for assign_course in assign_courses:
            course_id = assign_course.get('id', 0)
            result[course_id] = self.extract_assign_modules(assign_course.get('assignments', []))

        await self.add_submissions(result)
        await self.add_foreign_submissions(result)
        return result

    def extract_assign_modules(self, assignments: list[dict]) -> dict[int, dict]:
        result = {}
        for assign in assignments:
            assign_files = assign.get('introfiles', [])
            assign_files += assign.get('introattachments', [])

            self.set_props_of_files(assign_files, type='assign_file')

            assign_intro = assign.get('intro', '')
            if assign_intro != '':
                assign_files.append(
                    {
                        'filename': 'Assignment intro',
                        'filepath': '/',
                        'description': assign_intro,
                        'type': 'description',
                    }
                )

            result[assign.get('cmid', 0)] = {
                'id': assign.get('id', 0),
                'module_id': assign.get('cmid', 0),
                'is_group_assignment': bool(assign.get('teamsubmission')),
                'name': assign.get('name', ''),
                'timemodified': assign.get('timemodified', 0),
                'files': assign_files,
            }
        return result

    async def add_submissions(self, assignments: dict[int, dict[int, dict]]):
        """
        Fetches for the assignments list additionally the submissions
        @param assignments: Dictionary of all assignments, indexed by courses, then module id
        """
        if not self.config.get_download_submissions():
            return

        if self.version < 2016052300:  # 3.1
            return

        await self.remembered_answers.fetch_changes(assignments, self.SUBMISSION_AREAS)
        await self.run_async_load_function_on_mod_entries(assignments, self.load_submissions)

    async def add_foreign_submissions(self, assignments: dict[int, dict[int, dict]]):
        """
        Fetches for the assignments list additionally the submissions of other students
        @param assignments: Dictionary of all assignments, indexed by courses, then module id
        """
        if not self.config.get_download_submissions():
            return

        if self.version < 2013051400:  # 2.5
            return

        # get submissions of all students for all assignments (only teachers can see that)
        indexed_assignment_ids = self.get_indexed_ids_of_mod_instances(assignments)
        if len(indexed_assignment_ids) <= 0:
            return

        assignments_with_all_submissions = (
            await self.client.async_post('mod_assign_get_submissions', {'assignmentids': indexed_assignment_ids})
        ).get('assignments', [])

        if len(assignments_with_all_submissions) <= 0:
            return

        for course_id, modules in assignments.items():
            found_assignment_in_course = False
            for assignment in assignments_with_all_submissions:
                for _module_id, module in modules.items():
                    if assignment['assignmentid'] == module['id']:
                        found_assignment_in_course = True
                        break
                if found_assignment_in_course:
                    break
            if not found_assignment_in_course:
                continue
            # TODO: Extract the API call to get enrolled users, if we need the information also in another mod
            try:
                course_users = await self.client.async_post('core_enrol_get_enrolled_users', {'courseid': course_id})
            except RequestRejectedError:
                logging.debug("No access rights for enrolled users list of course %d", course_id)
                assignment_ids = {assignment.get('assignmentid') for assignment in assignments_with_all_submissions}
                for module in modules.values():
                    if module['id'] in assignment_ids:
                        self.add_unread_part(module, partial(_is_in_folder, '/all_submissions/'))
                continue

            for assignment in assignments_with_all_submissions:
                found_module = None
                for _module_id, module in modules.items():
                    if assignment['assignmentid'] == module['id']:
                        found_module = module
                        break
                if found_module is None:
                    continue

                for submission in assignment.get('submissions', []):
                    user_id = submission.get('userid', 0)
                    group_id = submission.get('groupid', 0)
                    subfolder = None
                    if user_id == 0:
                        # Its a group submission
                        found_users = []
                        group_name = None
                        for user in course_users:
                            for group in user.get('groups', []):
                                if group.get('id', 0) == group_id:
                                    found_users.append(user)
                                    if group_name is None:
                                        group_name = group.get('name')
                                    break
                        if len(found_users) == 0:
                            # should not happen
                            continue
                        all_usernames = ' & '.join(
                            (f"{user.get('fullname')} ({user.get('idnumber') or user.get('id', 0)})")
                            for user in found_users
                        )
                        subfolder = PT.to_valid_name(
                            f"{group_name or 'Unnamed group'} ({group_id}): {all_usernames}", is_file=False
                        )
                    else:
                        # Its a user submission
                        found_user = None
                        for user in course_users:
                            if user.get('id', 0) == user_id:
                                found_user = user
                                break
                        if found_user is None:
                            # should not happen
                            continue
                        subfolder = PT.to_valid_name(
                            f"{found_user.get('fullname')} ({found_user.get('idnumber') or found_user.get('id', 0)})",
                            is_file=False,
                        )
                    found_module['files'] += self._get_files_of_plugins(submission, f'/all_submissions/{subfolder}/')

    async def load_submissions(self, assign: dict):
        "Fetches for a given assign module the submissions"
        data = {'userid': self.user_id, 'assignid': assign.get('id', 0)}

        def can_change_unreported(submission: dict) -> bool:
            # Moodle reports neither that a hidden grade becomes visible nor that another member of the group changed
            # the submission. Without feedback in the answer, the call logs no view.
            is_graded = submission['lastattempt']['gradingstatus'] not in STATES_WITHOUT_GRADE
            return not submission['feedback'] and (is_graded or assign['is_group_assignment'])

        try:
            # Logs a view if the answer contains feedback
            submission, _ = await self.remembered_answers.fetch(
                assign['module_id'],
                assign.get('name', ''),
                'mod_assign_get_submission_status',
                data,
                select=self._select_submission,
                can_change_unreported=can_change_unreported,
            )
        except ActivityNotReadError as err:
            logging.warning('The submission of assignment "%s" could not be loaded: %s', assign.get('name', ''), err)
            self.add_unread_part(assign, partial(_is_in_folder, '/submissions/'))
            return
        assign['files'] += self._get_files_of_submission(submission)

    @classmethod
    def _select_submission(cls, answer: dict) -> dict:
        last_attempt = get_object(answer, 'lastattempt')
        feedback = get_object(answer, 'feedback')
        return {
            'lastattempt': {
                'gradingstatus': get_text(last_attempt, 'gradingstatus'),
                'submission': cls._select_plugins(get_object(last_attempt, 'submission')),
                'teamsubmission': cls._select_plugins(get_object(last_attempt, 'teamsubmission')),
            },
            'feedback': {
                **cls._select_plugins(feedback),
                'gradefordisplay': get_text(feedback, 'gradefordisplay'),
                'gradeddate': get_number(feedback, 'gradeddate'),
            }
            if feedback
            else {},
        }

    @staticmethod
    def _select_plugins(submission: dict) -> dict:
        return {
            'plugins': [
                {
                    'fileareas': [{'files': select_files(area, 'files')} for area in get_objects(plugin, 'fileareas')],
                    'editorfields': [
                        {'description': get_text(field, 'description') or '', 'text': get_text(field, 'text') or ''}
                        for field in get_objects(plugin, 'editorfields')
                    ],
                }
                for plugin in get_objects(submission, 'plugins')
            ]
        }

    def _get_files_of_submission(self, submission: dict) -> list[dict]:
        result = []
        # get own submission
        last_attempt = submission['lastattempt']
        last_submission = last_attempt['submission']
        last_team_submission = last_attempt['teamsubmission']
        # We could also extract previous attempts, but for now we are only interested in last attempt
        # Multiple attempts on assignments are very raw and therefore not implemented yet

        # get teachers feedback
        feedback = submission['feedback']

        base_file_path = '/submissions/'
        result += self._get_files_of_plugins(last_submission, base_file_path)
        result += self._get_files_of_plugins(last_team_submission, base_file_path)
        result += self._get_files_of_plugins(feedback, base_file_path)
        result += self._get_grade_of_feedback(feedback, base_file_path)

        return result

    def _get_grade_of_feedback(self, feedback: dict, base_file_path: str) -> list[dict]:
        grade_for_display = feedback.get('gradefordisplay')
        graded_date = feedback.get('gradeddate')
        if graded_date is None or grade_for_display is None:
            return []

        return [
            {
                'filename': 'grade',
                'filepath': base_file_path,
                'timemodified': graded_date,
                'description': grade_for_display,
                'type': 'description',
            }
        ]

    def _get_files_of_plugins(self, obj: dict, base_file_path: str) -> list[dict]:
        result = []
        plugins = obj.get('plugins', [])

        for plugin in plugins:
            # We could use the plugin name in the file structure, but it is most of the time unnecessary information
            for file_area in plugin.get('fileareas', []):
                files = file_area.get('files', [])
                self.set_props_of_files(files, type='submission_file')
                self.set_base_file_path_of_files(files, base_file_path)
                result += files

            for editor_field in plugin.get('editorfields', []):
                filename = editor_field.get('description', '')
                description = editor_field.get('text', '')
                if filename != '' and description != '':
                    result.append(
                        {
                            'filename': filename,
                            'description': description,
                            'type': 'description',
                            'filepath': base_file_path,
                        }
                    )

        return result
