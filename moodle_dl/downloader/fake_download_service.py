import asyncio
import logging
import os
import platform
from pathlib import Path

from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.shortcuts import TEXT_EXTENSION, can_have_shortcut
from moodle_dl.downloader.task import Task
from moodle_dl.types import Course, DownloadStatus, MoodleDlOpts


class FakeDownloadService:
    """
    FakeDownloadService fakes a DownloadService.
    This way a local database of Moodle's current files can be created without actually downloading the files.
    """

    def __init__(self, courses: list[Course], config: ConfigHelper, opts: MoodleDlOpts, database: StateRecorder):
        self.courses = courses
        self.opts = opts
        self.config = config
        self.database = database

        self.status = DownloadStatus()
        self.all_tasks: list[Task] = []

    def get_failed_tasks(self):
        """
        Return a list of failed downloads.
        No download can fail, so this is only a dummy function.
        """
        return []

    def request_stop(self) -> None:
        "Changes nothing: it only writes to the database, which is over in a moment."

    async def run(self):
        # delete files, that should be deleted
        self.database.batch_delete_files(self.courses)

        for course in self.courses:
            self._save_files(course)
            # Ctrl+C can end the run only here.
            await asyncio.sleep(0)

        logging.info('All files stored in the Database!')

    def _save_files(self, course: Course) -> None:
        for file in course.files:
            if file.is_move_to_new_name:
                # With its old name in the database, the next sync that moves files finds it.
                continue

            if file.moved and os.path.exists(file.old_file.saved_to):
                # Nothing is moved on disk here, so the file stays where it is.
                file.saved_to = file.old_file.saved_to
                self.database.save_file(file, course.id, course.fullname)

            elif file.deleted is False:
                save_destination = Task.gen_path(self.config.get_download_path(), course, file)
                filename = course.naming.to_valid_name(file.content_filename, is_file=True)

                if file.view_logging_mod is not None:
                    # yt-dlp would choose the name, and another file can already have the one Moodle knows.
                    file.saved_to = ''

                elif file.content_type == 'description':
                    file.saved_to = str(Path(save_destination) / (filename + '.md'))

                elif file.content_type == 'html':
                    file.saved_to = str(Path(save_destination) / (filename + '.html'))

                elif file.module_modname.startswith('url'):
                    file.saved_to = str(Path(save_destination) / (filename + '.desktop'))
                    if os.name == 'nt' or platform.system() == "Darwin":
                        file.saved_to = str(Path(save_destination) / (filename + '.URL'))
                    if not can_have_shortcut(str(file.content_fileurl)):
                        file.saved_to = str(Path(save_destination) / f'{filename}.{TEXT_EXTENSION}')
                else:
                    file.saved_to = str(Path(save_destination) / filename)

                self.database.save_file(file, course.id, course.fullname)
