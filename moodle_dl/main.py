import argparse
import asyncio
import logging
import os
import sys
import traceback
from logging.handlers import RotatingFileHandler
from shutil import which

import colorlog
import requests  # noqa: F401 pylint: disable=unused-import
import sentry_sdk
import urllib3

try:
    # In unix readline needs to be loaded so that arrow keys work in input
    import readline  # pylint: disable=unused-import # noqa: F401
except ImportError:
    pass

from colorama import just_fix_windows_console

from moodle_dl.cli import (
    ConfigWizard,
    DatabaseManager,
    MoodleWizard,
    NotificationsWizard,
    init_config,
)
from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.download_service import DownloadService
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.notifications import get_all_notify_services
from moodle_dl.run_options import (
    RUN_OPTION_DEFAULTS,
    use_command_line_run_options,
    use_saved_run_options,
)
from moodle_dl.types import MoodleDlOpts
from moodle_dl.utils import PathTools as PT
from moodle_dl.utils import ProcessLock, check_debug
from moodle_dl.version import __version__


class ReRaiseOnError(logging.StreamHandler):
    "A logging-handler class which allows the exception-catcher of i.e. PyCharm to intervene"

    def emit(self, record):
        if hasattr(record, 'exception'):
            raise record.exception


def choose_task(config: ConfigHelper, opts: MoodleDlOpts):
    if opts.add_all_visible_courses:
        ConfigWizard(config, opts).interactively_add_all_visible_courses()
    elif opts.change_notification_mail:
        NotificationsWizard(config, opts).interactively_configure_mail()
    elif opts.change_notification_telegram:
        NotificationsWizard(config, opts).interactively_configure_telegram()
    elif opts.change_notification_discord:
        NotificationsWizard(config, opts).interactively_configure_discord()
    elif opts.change_notification_ntfy:
        NotificationsWizard(config, opts).interactively_configure_ntfy()
    elif opts.change_notification_xmpp:
        NotificationsWizard(config, opts).interactively_configure_xmpp()
    elif opts.config:
        ConfigWizard(config, opts).interactively_acquire_config()
    elif opts.delete_old_files:
        DatabaseManager(config, opts).delete_old_files()
    elif opts.manage_database:
        DatabaseManager(config, opts).interactively_manage_database()
    elif opts.new_token:
        MoodleWizard(config, opts).interactively_acquire_token(use_stored_url=True)
    else:
        run_main(config, opts)


def connect_sentry(config: ConfigHelper) -> bool:
    "Return True if connected"
    try:
        sentry_dsn = config.get_property('sentry_dsn')
        if sentry_dsn:
            sentry_sdk.init(sentry_dsn)
            return True
    except (ValueError, sentry_sdk.utils.BadDsn, sentry_sdk.utils.ServerlessTimeoutWarning):
        pass
    return False


def run_main(config: ConfigHelper, opts: MoodleDlOpts):
    sentry_connected = connect_sentry(config)
    notify_services = get_all_notify_services(config)

    # TODO: Change this
    PT.restricted_filenames = config.get_restricted_filenames()

    try:
        moodle = MoodleService(config, opts)

        logging.debug('Checking for changes for the configured Moodle-Account....')
        database = StateRecorder(config, opts)
        changed_courses = asyncio.run(moodle.fetch_state(database))

        if opts.log_responses:
            logging.info("All JSON-responses from Moodle have been written to the responses.log file.")
            return

        logging.debug('Start downloading changed files...')

        if opts.without_downloading_files:
            downloader = FakeDownloadService(changed_courses, config, opts, database)
        else:
            downloader = DownloadService(changed_courses, config, opts, database)
        downloader.run()
        failed_downloads = downloader.get_failed_tasks()

        changed_courses_to_notify = database.changes_to_notify()

        if len(changed_courses_to_notify) > 0:
            for service in notify_services:
                service.notify_about_changes_in_moodle(changed_courses_to_notify)

            database.notified(changed_courses_to_notify)

        else:
            logging.info('No changes found for the configured Moodle-Account.')

        if len(failed_downloads) > 0:
            for service in notify_services:
                service.notify_about_failed_downloads(failed_downloads)

    except BaseException as base_err:
        if sentry_connected:
            sentry_sdk.capture_exception(base_err)

        short_error = str(base_err)
        if not short_error or short_error.isspace():
            short_error = traceback.format_exc(limit=1)

        for service in notify_services:
            service.notify_about_error(short_error)

        raise base_err


def setup_logger(opts: MoodleDlOpts) -> logging.Handler:
    "Set up logging and return the console handler, so that set_log_verbosity() can be called again."
    file_log_handler = RotatingFileHandler(
        PT.make_path(opts.log_file_path, 'MoodleDL.log'),
        mode='a',
        maxBytes=1 * 1024 * 1024,
        backupCount=2,
        encoding='utf-8',
        delay=0,
    )
    file_log_handler.setFormatter(
        logging.Formatter('%(asctime)s  %(levelname)s  {%(module)s}  %(message)s', '%Y-%m-%d %H:%M:%S')
    )
    stdout_log_handler = colorlog.StreamHandler()

    app_log = logging.getLogger()
    app_log.addHandler(stdout_log_handler)
    if opts.log_to_file:
        app_log.addHandler(file_log_handler)
    set_log_verbosity(opts, stdout_log_handler)

    if check_debug():
        logging.info('Debug-Mode detected. Errors will be re-risen.')
        app_log.addHandler(ReRaiseOnError())

    return stdout_log_handler


def set_log_verbosity(opts: MoodleDlOpts, console_handler: logging.Handler) -> None:
    if sys.stdout.isatty() and not opts.verbose:
        console_handler.setFormatter(colorlog.ColoredFormatter('%(log_color)s%(asctime)s %(message)s', '%H:%M:%S'))
    else:
        console_handler.setFormatter(
            colorlog.ColoredFormatter(
                '%(log_color)s%(asctime)s  %(levelname)s  {%(module)s}  %(message)s', '%Y-%m-%d %H:%M:%S'
            )
        )

    app_log = logging.getLogger()
    if opts.quiet:
        app_log.setLevel(logging.ERROR)
    elif opts.verbose:
        app_log.setLevel(logging.DEBUG)
    else:
        app_log.setLevel(logging.INFO)

    if opts.verbose:
        logging.debug('moodle-dl version: %s', __version__)
        logging.debug('python version: %s', ".".join(map(str, sys.version_info[:3])))
        ffmpeg_available = which('ffmpeg') is not None
        logging.debug('Is ffmpeg available: %s', ffmpeg_available)
    else:
        logging.getLogger("requests").setLevel(logging.WARNING)
        logging.getLogger("urllib3").setLevel(logging.WARNING)
        logging.getLogger('asyncio').setLevel(logging.WARNING)
        urllib3.disable_warnings()


def _add_switch(parser: argparse.ArgumentParser, short_flag: str, long_flag: str, dest: str, help_text: str):
    "Add a flag and its --no- form. The value stays None if neither is given, so config.json can decide."
    parser.add_argument(short_flag, long_flag, dest=dest, default=None, action='store_true', help=help_text)
    parser.add_argument(
        long_flag.replace('--', '--no-', 1),
        dest=dest,
        action='store_false',
        default=None,
        help=f'Turn {long_flag} off, even if it is saved in config.json.',
    )


def get_parser():
    def _dir_path(path):
        if os.path.isdir(path):
            return path
        raise argparse.ArgumentTypeError(f'"{str(path)}" is not a valid path. Make sure the directory exists.')

    parser = argparse.ArgumentParser(
        description=('Moodle-DL helps you download all the course files from your Moodle account.')
    )
    group = parser.add_mutually_exclusive_group()

    group.add_argument(
        '-i',
        '--init',
        dest='init',
        default=False,
        action='store_true',
        help=(
            'Create an initial configuration. A CLI configuration wizard will lead you through'
            + ' the initial configuration.'
        ),
    )

    group.add_argument(
        '-c',
        '--config',
        dest='config',
        default=False,
        action='store_true',
        help=(
            'Start the configuration utility. It allows you to make almost all available moodle-dl settings'
            + ' conveniently via the CLI configuration wizard.'
        ),
    )

    group.add_argument(
        '-nt',
        '--new-token',
        dest='new_token',
        default=False,
        action='store_true',
        help=('Obtain a new login token. Use it if the saved token gets rejected by your Moodle.'),
    )

    group.add_argument(
        '-cm',
        '--change-notification-mail',
        dest='change_notification_mail',
        default=False,
        action='store_true',
        help=('Activate / deactivate / change the settings for receiving notifications via e-mail.'),
    )

    group.add_argument(
        '-ct',
        '--change-notification-telegram',
        dest='change_notification_telegram',
        default=False,
        action='store_true',
        help=('Activate / deactivate / change the settings for receiving notifications via Telegram.'),
    )

    group.add_argument(
        '-cd',
        '--change-notification-discord',
        dest='change_notification_discord',
        default=False,
        action='store_true',
        help=('Activate / deactivate / change the settings for receiving notifications via Discord.'),
    )

    group.add_argument(
        '-cn',
        '--change-notification-ntfy',
        dest='change_notification_ntfy',
        default=False,
        action='store_true',
        help=('Activate / deactivate / change the settings for receiving notifications via ntfy.'),
    )

    group.add_argument(
        '-cx',
        '--change-notification-xmpp',
        dest='change_notification_xmpp',
        default=False,
        action='store_true',
        help=('Activate / deactivate / change the settings for receiving notifications via XMPP.'),
    )

    group.add_argument(
        '-md',
        '--manage-database',
        dest='manage_database',
        default=False,
        action='store_true',
        help=(
            'Manage the offline database. It allows you to delete entries from the database'
            + ' that are no longer available locally so that they can be downloaded again.'
        ),
    )

    group.add_argument(
        '-dof',
        '--delete-old-files',
        dest='delete_old_files',
        default=False,
        action='store_true',
        help=(
            'Delete old copies of files. It allows you to delete entries from the database'
            + ' and from local file system.'
        ),
    )

    group.add_argument(
        '--log-responses',
        dest='log_responses',
        default=False,
        action='store_true',
        help=(
            'Generate a responses.log file in which all JSON responses from your Moodle are logged'
            + ' along with the requested URLs.'
        ),
    )

    group.add_argument(
        '--add-all-visible-courses',
        dest='add_all_visible_courses',
        default=False,
        action='store_true',
        help='Add all courses visible to the user to the configuration file.',
    )

    group.add_argument(
        '--version',
        action='version',
        version='moodle-dl ' + __version__,
        help='Print program version and exit',
    )

    parser.add_argument(
        '-sso',
        '--sso',
        dest='sso',
        default=False,
        action='store_true',
        help=(
            'Use SSO login instead of normal login. This flag can be used together with --init and -nt.'
            + ' You will be guided through the Single Sign On (SSO) login process'
            + ' during initialization or new token retrieval.'
        ),
    )

    parser.add_argument(
        '-u',
        '--username',
        dest='username',
        default=None,
        type=str,
        help=('Specify username to skip the query when creating a new token.'),
    )

    parser.add_argument(
        '-pw',
        '--password',
        dest='password',
        default=None,
        type=str,
        help=('Specify password to skip the query when creating a new token.'),
    )

    parser.add_argument(
        '-tk',
        '--token',
        dest='token',
        default=None,
        type=str,
        help=('Specify token to skip the interactive login procedure.'),
    )
    parser.add_argument(
        '-p',
        '--path',
        dest='path',
        default='.',
        type=_dir_path,
        help=(
            'Sets the location of the configuration, logs and downloaded files. PATH must be an'
            + ' existing directory in which you have read and write access. (default: current working directory)'
        ),
    )

    parser.add_argument(
        '-mpac',
        '--max-parallel-api-calls',
        dest='max_parallel_api_calls',
        type=int,
        help=(
            'Sets the number of max parallel Moodle Mobile API calls.'
            + f' (default: {RUN_OPTION_DEFAULTS["max_parallel_api_calls"]})'
        ),
    )

    parser.add_argument(
        '-mpd',
        '--max-parallel-downloads',
        dest='max_parallel_downloads',
        type=int,
        help=(
            'Sets the number of max parallel downloads.'
            + f' (default: {RUN_OPTION_DEFAULTS["max_parallel_downloads"]})'
        ),
    )

    parser.add_argument(
        '-mpyd',
        '--max-parallel-yt-dlp',
        dest='max_parallel_yt_dlp',
        type=int,
        help=(
            'Sets the number of max parallel downloads using yt-dlp.'
            + f' (default: {RUN_OPTION_DEFAULTS["max_parallel_yt_dlp"]})'
        ),
    )

    parser.add_argument(
        '-dcs',
        '--download-chunk-size',
        dest='download_chunk_size',
        type=int,
        help=(
            'Sets the chunk size in bytes used when downloading files.'
            + f' (default: {RUN_OPTION_DEFAULTS["download_chunk_size"]})'
        ),
    )

    parser.add_argument(
        '-iye',
        '--ignore-ytdl-errors',
        dest='ignore_ytdl_errors',
        default=False,
        action='store_true',
        help=(
            'Ignore errors that occur when downloading with the help of yt-dlp.'
            + ' Thus, no further attempt will be made to download the file using yt-dlp.'
            + ' By default, yt-dlp errors are critical, so the download of the corresponding file'
            + ' will be aborted and when you run moodle-dl again, the download will be repeated.'
        ),
    )

    parser.add_argument(
        '-wdf',
        '--without-downloading-files',
        dest='without_downloading_files',
        default=False,
        action='store_true',
        help=(
            'Do not download any file. This allows the local database to be updated'
            + ' without having to download all files.'
        ),
    )

    parser.add_argument(
        '-mplw',
        '--max-path-length-workaround',
        dest='max_path_length_workaround',
        default=False,
        action='store_true',
        help=(
            'Make all paths absolute in order to workaround the max_path limitation on Windows.'
            + ' To use relative paths on Windows you should disable the max_path limitation see:'
            + ' https://docs.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation'
        ),
    )

    _add_switch(
        parser,
        '-ais',
        '--allow-insecure-ssl',
        dest='allow_insecure_ssl',
        help_text='Allow connections to unpatched servers. Use this option if your server uses a very old SSL version.',
    )
    _add_switch(
        parser,
        '-uac',
        '--use-all-ciphers',
        dest='use_all_ciphers',
        help_text=(
            'Allow connections to servers that use insecure ciphers.'
            + ' Use this option if your server uses an insecure cipher.'
        ),
    )
    _add_switch(
        parser,
        '-scv',
        '--skip-cert-verify',
        dest='skip_cert_verify',
        help_text='Don\'t verify TLS certificates. This option should only be used in non production environments.',
    )

    _add_switch(
        parser,
        '-v',
        '--verbose',
        dest='verbose',
        help_text='Print various debugging information',
    )

    parser.add_argument(
        '-q',
        '--quiet',
        dest='quiet',
        default=False,
        action='store_true',
        help='Sets the log level to error',
    )

    parser.add_argument(
        '--gui',
        dest='gui',
        default=False,
        action='store_true',
        help='Launch the graphical user interface. Requires PySide6 (install with: pip install moodle-dl[gui]).',
    )

    parser.add_argument(
        '-ltf',
        '--log-to-file',
        dest='log_to_file',
        default=False,
        action='store_true',
        help='Log all output additionally to a log file called MoodleDL.log',
    )

    parser.add_argument(
        '-lfp',
        '--log-file-path',
        dest='log_file_path',
        default=None,
        type=_dir_path,
        help=(
            'Sets the location of the log files created with --log-to-file. PATH must be an existing directory'
            + ' in which you have read and write access. (default: same as --path)'
        ),
    )

    return parser


def post_process_opts(opts: MoodleDlOpts):
    if opts.log_file_path is None:
        opts.log_file_path = opts.path

    if opts.max_path_length_workaround:
        opts.path = PT.win_max_path_length_workaround(opts.path)

    use_command_line_run_options(opts)
    return opts


def _apply_saved_run_options(opts: MoodleDlOpts, config: ConfigHelper, console_handler: logging.Handler) -> None:
    was_verbose = opts.verbose
    use_saved_run_options(opts, config)
    if opts.verbose != was_verbose:
        set_log_verbosity(opts, console_handler)


# --- called at the program invocation: -------------------------------------
def main(args=None):
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    just_fix_windows_console()
    opts = post_process_opts(MoodleDlOpts(**vars(get_parser().parse_args(args))))
    console_handler = setup_logger(opts)
    config = ConfigHelper(opts)

    if opts.gui:
        try:
            config.load()
            _apply_saved_run_options(opts, config, console_handler)
        except ValueError:
            logging.debug('No usable configuration yet, the GUI starts with the login page.')

        try:
            from moodle_dl.gui import gui_main

            gui_main(opts)
        except ImportError:
            logging.error('PySide6 is required for the GUI. Install it with: pip install moodle-dl[gui]')
            sys.exit(1)
        sys.exit(0)

    if opts.init:
        init_config(config, opts)
        sys.exit(0)
    else:
        try:
            config.load()
        except ConfigHelper.NoConfigError as err_config:
            logging.error('Error: %s', err_config)
            logging.warning('You can create a configuration with the --init option')
            sys.exit(-1)
        _apply_saved_run_options(opts, config, console_handler)

    try:
        if not check_debug():
            ProcessLock.lock(config.get_misc_files_path())

        choose_task(config, opts)

        logging.info('All done. Exiting..')
        ProcessLock.unlock(config.get_misc_files_path())
    except BaseException as base_err:  # pylint: disable=broad-except
        if not isinstance(base_err, ProcessLock.LockError):
            ProcessLock.unlock(config.get_misc_files_path())

        if opts.verbose or check_debug():
            logging.error(traceback.format_exc(), extra={'exception': base_err})
        else:
            logging.error('Exception: %s', base_err)

        logging.debug('Exception-Handling completed. Exiting...')

        sys.exit(1)
