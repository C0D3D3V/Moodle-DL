from moodle_dl.cli.prompts import Cutie
from moodle_dl.config import ConfigHelper
from moodle_dl.core.archive import delete_old_files, forget_files, load_missing_files, load_old_files
from moodle_dl.core.session import Session
from moodle_dl.types import Course, File, MoodleDlOpts
from moodle_dl.utils import Log


class DatabaseManager:
    def __init__(self, config: ConfigHelper, opts: MoodleDlOpts):
        self.session = Session(opts, config)

    def interactively_manage_database(self):
        courses = load_missing_files(self.session)

        print(
            'This management tool will navigate you through a menu to'
            + ' selectively remove file entries from the database so'
            + ' that these files can be downloaded again.'
        )

        Log.warning(
            'Only files that are missing locally but stored in the local'
            + ' database are displayed in this tool. If a file is not missing'
            + ' from a course, it will not be listed here at all.  Also, only'
            + ' courses that are selected for download are displayed.'
        )

        Log.magenta(
            'For more complicated operations on the database a DB browser for SQLite'
            + ' is advantageous (https://sqlitebrowser.org/).'
        )

        if not courses:
            print('No files are missing locally but stored in the local database. Nothing to do.')
            return

        files = self._select_files(
            courses,
            'From which sections you want to select files?',
            'Which of the files should be removed form the database, so that they will be re-downloaded?',
        )
        forget_files(self.session, files)

    def delete_old_files(self):
        courses = load_old_files(self.session)

        if not courses:
            print('No old copies of files found. Nothing to do.')
            return

        print(
            'This management tool will navigate you through a menu to'
            + ' selectively remove old copies of files from the database '
            + ' and form the file system'
        )

        files = self._select_files(
            courses, 'From which sections you want to delete old files?', 'Which of the files should be deleted?'
        )
        result = delete_old_files(self.session, files)
        print(f'Deleted {result.deleted_files} old files.')
        if result.kept_files > 0:
            print(f'{result.kept_files} files were kept, see the warnings above.')

    @staticmethod
    def _select_files(courses: list[Course], question_for_sections: str, question_for_files: str) -> list[File]:
        "Asks for a course, for its sections, and then for the files in them."
        print('Choose one of the courses:')
        print('[Confirm your selection with the Enter key]')
        print('')
        course = courses[Cutie.select(options=[Log.blue_str(course.fullname) for course in courses])]

        sections = list(dict.fromkeys(file.section_name for file in course.files))
        print(question_for_sections)
        print('[You can select with the space bar and confirm your selection with the enter key]')
        print('')
        # The first option stands for all others.
        selected = Cutie.select_multiple(
            options=[Log.magenta_str(option) for option in ('[All sections]', *sections)], minimal_count=1
        )
        selected_sections = sections if 0 in selected else [sections[number - 1] for number in selected]

        files = [file for file in course.files if file.section_name in selected_sections]
        print(question_for_files)
        print('[You can select with the space bar and confirm your selection with the enter key]')
        print('')
        selected = Cutie.select_multiple(
            options=[Log.cyan_str(option) for option in ('[All files]', *(file.content_filename for file in files))]
        )
        return files if 0 in selected else [files[number - 1] for number in selected]
