from moodle_dl.downloader.task import Task
from moodle_dl.error_text import describe_error, describe_traceback
from moodle_dl.failures import classify_failed_download
from moodle_dl.left_out_courses import LeftOutCourse
from moodle_dl.notifications.notification_service import NotificationService
from moodle_dl.run_options import format_flags_for_unencrypted_servers
from moodle_dl.types import Course
from moodle_dl.utils import Log


class ConsoleService(NotificationService):
    def notify_about_changes_in_moodle(self, changes: list[Course]) -> None:
        """
        Creates a terminal output about the downloaded changes.
        @param changes: A list of changed courses with changed files.
        """
        print('\n')

        diff_count = 0
        for course in changes:
            diff_count += len(course.files)

        if diff_count > 0:
            Log.success(f'{diff_count} changes found for the configured Moodle-Account.')

        for course in changes:
            if len(course.files) == 0:
                continue

            Log.blue(course.fullname)

            for file in course.files:
                saved_to_path = file.saved_to
                if file.new_file is not None:
                    saved_to_path = file.new_file.saved_to
                if file.modified:
                    Log.yellow('≠\t' + saved_to_path)
                elif file.moved:
                    if file.new_file is not None:
                        print(Log.cyan_str('<->\t' + file.saved_to) + Log.green_str(' ==> ' + saved_to_path))

                    else:
                        print(Log.cyan_str('<->\t' + saved_to_path))

                elif file.deleted:
                    print(Log.magenta_str('-\t' + saved_to_path))

                else:
                    print(Log.green_str('+\t' + saved_to_path))
            print('\n')

    def notify_about_error(self, error: BaseException):
        description = describe_error(error)
        if description == type(error).__name__:
            # Without a message, only the place in the code helps.
            description = describe_traceback(error)
        Log.error(f'The following error occurred during execution:\n{description}')

    def notify_about_failed_downloads(self, failed_downloads: list[Task]):
        if len(failed_downloads) > 0:
            print('')
            Log.warning(
                'Error while trying to download files, look at the log for more details. List of failed downloads:'
            )
            print('')

        for task in failed_downloads:
            Log.cyan(task.filename)
            Log.error(f'\t{task.status.get_error_text()}')

        servers = {classify_failed_download(task.status.error).server_to_allow for task in failed_downloads} - {''}
        if servers:
            print('')
            Log.warning(
                f'To load the files from {" and ".join(sorted(servers))} all the same, use'
                f' {" ".join(format_flags_for_unencrypted_servers(sorted(servers)))}.'
                ' Dangerous: others in the same network could then read the key to your account.'
            )

        print('')

    def notify_about_left_out_courses(self, courses: list[LeftOutCourse]) -> None:
        "The log names them, and it stands in the terminal too."
