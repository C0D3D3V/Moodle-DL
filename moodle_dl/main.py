import argparse
import asyncio
import logging
import os
import re
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, NoReturn

import requests  # noqa: F401 pylint: disable=unused-import
import sentry_sdk
from sentry_sdk.integrations.argv import ArgvIntegration
from sentry_sdk.integrations.logging import LoggingIntegration

try:
    # In unix readline needs to be loaded so that arrow keys work in input
    import readline  # pylint: disable=unused-import # noqa: F401
except ImportError:
    pass

from colorama import just_fix_windows_console

from moodle_dl.censoring import PROGRAM_LOG, censor, censor_nested
from moodle_dl.cli import (
    ConfigWizard,
    DatabaseManager,
    MoodleWizard,
    NotificationsWizard,
    init_config,
)
from moodle_dl.cli.improving_pages import clean_quizzes_and_lessons
from moodle_dl.cli.moved_folder import UnclearFolderError, follow_moved_folder
from moodle_dl.cli.public_courses import add_public_courses, remove_public_courses
from moodle_dl.cli.switched_off import tell_once_what_is_off
from moodle_dl.config import ConfigHelper
from moodle_dl.config_reading import UnreadableSettingError
from moodle_dl.core.errors import LoginNeededError
from moodle_dl.core.moved_folder import UnreadableDatabaseError
from moodle_dl.core.moved_moodle import note_former_address
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.run_lock import run_lock
from moodle_dl.core.session import Session
from moodle_dl.core.sync import plan_sync, report_failed_run, sync
from moodle_dl.core.unencrypted_servers import NoServerError, read_unencrypted_server
from moodle_dl.error_text import describe_error, describe_error_with_type, describe_traceback, shorten_addresses
from moodle_dl.logging_setup import (
    add_log_file,
    log_environment,
    path_of_log_file,
    set_log_verbosity,
    setup_logger,
)
from moodle_dl.lost_output import (
    find_log_folder,
    is_output_lost,
    log_to_file_instead,
    replace_missing_output,
)
from moodle_dl.notifications import get_all_notify_services
from moodle_dl.notifications.notification_service import NotificationService
from moodle_dl.packaged_program import (
    CHECK_BROWSER_OPTION,
    TRY_UPDATE_OPTION,
    ignore_programs_in_current_folder,
    is_packaged,
    tell_setup_that_moodle_dl_runs,
)
from moodle_dl.run_options import (
    FLAG_FOR_UNENCRYPTED_SERVERS,
    RUN_OPTION_DEFAULTS,
    use_command_line_run_options,
)
from moodle_dl.types import MoodleDlOpts
from moodle_dl.utils import PathTools as PT
from moodle_dl.utils import check_debug
from moodle_dl.version import __version__

_STOPPED_AFTER_SAVED_STEPS = 'Stopped. Completed settings are saved.'


def choose_task(config: ConfigHelper, opts: MoodleDlOpts):
    with _ending_if_stopped(_STOPPED_AFTER_SAVED_STEPS if opts.config else 'Stopped.'):
        was_wizard_chosen = _run_chosen_wizard(config, opts)
    if was_wizard_chosen:
        return
    if opts.full_sync or not opts.clean_quizzes_and_lessons:
        run_main(config, opts)
    if opts.clean_quizzes_and_lessons:
        clean_quizzes_and_lessons(config, opts)


@contextmanager
def _ending_if_stopped(message: str) -> Iterator[None]:
    "Around the questions of a wizard, for Ctrl+C and Ctrl+D"
    try:
        yield
    except (KeyboardInterrupt, EOFError):
        # The cursor still stands behind the question.
        print('')
        logging.warning(message)
        sys.exit(1)


def _run_chosen_wizard(config: ConfigHelper, opts: MoodleDlOpts) -> bool:
    "@return: False if the options ask for no wizard"
    if opts.add_all_visible_courses:
        ConfigWizard(config, opts).interactively_add_all_visible_courses()
    elif opts.add_public_courses is not None:
        add_public_courses(config, opts)
    elif opts.remove_public_courses is not None:
        remove_public_courses(config, opts)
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
    elif opts.logout:
        MoodleWizard(config, opts).log_out()
    else:
        return False
    return True


def connect_sentry(config: ConfigHelper) -> bool:
    "Return True if connected"
    try:
        sentry_dsn = config.get_property('sentry_dsn')
        if sentry_dsn and not isinstance(sentry_dsn, str):
            logging.error('The option "sentry_dsn" in config.json must be a text. Errors are not reported to Sentry.')
            return False
        if sentry_dsn:
            sentry_sdk.init(
                sentry_dsn,
                # Local variables hold cookies, passwords and the autologin key.
                data_collection={'stack_frame_variables': False},
                # Sentry logs are a separate stream that before_send does not see, so level stays None.
                integrations=[LoggingIntegration(level=None, event_level=logging.ERROR)],
                # The command line can contain a password or a token.
                disabled_integrations=[ArgvIntegration()],
                # By default, Sentry adds headers of its own to every request, also to Moodle and to linked websites.
                trace_propagation_targets=[],
                # An event also carries the URLs of earlier requests, and they contain the token.
                before_send=lambda event, _hint: _censor_event(event),
                # The name of the logger. Sentry itself notes the command line of each program as `subprocess`.
                before_breadcrumb=lambda crumb, _hint: (
                    None if crumb.get('category') in (PROGRAM_LOG.name, 'subprocess') else crumb
                ),
            )
            return True
    except sentry_sdk.utils.BadDsn:
        logging.error('The option "sentry_dsn" in config.json is no valid DSN. Errors are not reported to Sentry.')
    except (ValueError, sentry_sdk.utils.ServerlessTimeoutWarning):
        pass
    return False


def _censor_event(event: dict[str, Any]) -> dict[str, Any] | None:
    "@return: None if Sentry must not get it"
    if event.get('logger') == PROGRAM_LOG.name:
        return None
    # The errors of subprocess quote the command line, also as the context of another error.
    for error in event.get('exception', {}).get('values', []):
        if error.get('module') == 'subprocess':
            error['value'] = ''
    return censor_nested(event, shorten_addresses)


def run_main(config: ConfigHelper, opts: MoodleDlOpts):
    sentry_connected = connect_sentry(config)
    notify_services = get_all_notify_services(config)

    session = Session(opts, config)
    tell_once_what_is_off(config)

    def report(error: BaseException) -> None:
        if sentry_connected:
            sentry_sdk.capture_exception(error)
        report_failed_run(notify_services, error)

    def ask_for_login(error: LoginNeededError) -> None:
        if MoodleWizard(config, opts).log_in_again(error):
            raise _LoggedInAgainError
        report(error)

    try:
        try:
            _run_once(session, notify_services, ask_for_login)
        except _LoggedInAgainError:
            _run_once(session, notify_services, report)
    except (SystemExit, LoginNeededError):
        # The login has said why, or the run has handed its error to report().
        raise
    except BaseException as base_err:
        report(base_err)
        raise


class _LoggedInAgainError(Exception):
    "The run has to start once more."


def _run_once(
    session: Session, notify_services: list[NotificationService], on_needed_login: Callable[[LoginNeededError], None]
) -> None:
    if session.opts.log_responses:
        try:
            asyncio.run(plan_sync(session, RunControl()))
        except LoginNeededError as error:
            on_needed_login(error)
            raise
        logging.info("All JSON-responses from Moodle have been written to the responses.log file.")
    else:
        sync(session, RunControl(), notify_services, on_needed_login)


class _UsageError(Exception):
    "The cause of the SystemExit of argparse. Its text is the message without the usage."


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str):
        try:
            super().error(message)
        except SystemExit as exit_request:
            raise exit_request from _UsageError(_without_values_of_options(message))


def _without_values_of_options(message: str) -> str:
    "argparse quotes unknown arguments as they are, and after a typing error these can be a password or a token."
    unknown_arguments = 'unrecognized arguments: '
    if message.startswith(unknown_arguments):
        arguments = message.removeprefix(unknown_arguments).split()
        message = unknown_arguments + ' '.join(name if name.startswith('--') else '...' for name in arguments)
    message = re.sub(r'(ignored explicit argument ).*', r'\1...', message)
    return re.sub(r'(--[\w-]+)=\S*', r'\1=...', message)


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f'{value!r} is not a whole number above 0')
    return number


def _unencrypted_server(value: str) -> str:
    try:
        return read_unencrypted_server(value)
    except NoServerError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _add_number(parser: argparse.ArgumentParser, short_flag: str, long_flag: str, dest: str, help_text: str):
    "Add a flag for a whole number above 0. The value stays None if it is not given, so config.json can decide."
    help_text += f' (default: {RUN_OPTION_DEFAULTS[dest]})'
    parser.add_argument(short_flag, long_flag, dest=dest, default=None, type=_positive_int, help=help_text)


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

    parser = _ArgumentParser(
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
        '--logout',
        dest='logout',
        default=False,
        action='store_true',
        help='Remove the login and the Moodle cookies from this computer. All files and settings stay.',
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
        '--clean-quizzes-and-lessons',
        dest='clean_quizzes_and_lessons',
        default=False,
        action='store_true',
        help=(
            'Clean the quizzes and lessons that versions up to 2.3.13 saved, because these pages load scripts from'
            ' other servers each time you open them. Your answers stay as they are, only the look of the pages changes.'
            ' This can not be undone. It needs no Moodle. Together with --full-sync, the sync comes first. Without'
            ' --full-sync, there is no sync, so options like --without-downloading-files do nothing.'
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
        '--add-public-course',
        dest='add_public_courses',
        metavar='COURSE',
        default=None,
        action='append',
        help=(
            'Add a public course, which is a course that you can open without being enrolled. COURSE is its number, its'
            ' address or a part of its name. It is checked before it is saved. Can be given several times.'
        ),
    )

    group.add_argument(
        '--remove-public-course',
        dest='remove_public_courses',
        metavar='NUMBER',
        default=None,
        type=int,
        action='append',
        help='Do not download this public course any more. Its files stay. Can be given several times.',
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
        '--moodle-moved-from',
        dest='moodle_moved_from',
        metavar='ADDRESS',
        default=None,
        type=str,
        help=(
            'Your Moodle was at this address before and has moved to the one of the login. The files in the folder then'
            ' belong to the new address. Needed once.'
        ),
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

    _add_number(
        parser,
        '-mpac',
        '--max-parallel-api-calls',
        dest='max_parallel_api_calls',
        help_text='Sets the number of max parallel Moodle Mobile API calls.',
    )

    _add_number(
        parser,
        '-mpd',
        '--max-parallel-downloads',
        dest='max_parallel_downloads',
        help_text='Sets the number of max parallel downloads.',
    )

    _add_number(
        parser,
        '-mpyd',
        '--max-parallel-yt-dlp',
        dest='max_parallel_yt_dlp',
        help_text='Sets the number of max parallel downloads using yt-dlp or an external program.',
    )

    _add_number(
        parser,
        '-dcs',
        '--download-chunk-size',
        dest='download_chunk_size',
        help_text='Sets the chunk size in bytes used when downloading files.',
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
        '-fs',
        '--full-sync',
        dest='full_sync',
        default=False,
        action='store_true',
        help=(
            'Read everything again that is normally read only after a change (forums and calendars), and download what'
            + ' is missing. Useful once after an update, because older versions did not download all files.'
            + ' It can take several minutes. Submissions and lessons are not read again.'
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
            + ' https://docs.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation.'
            + ' A start with a double click uses this only together with --path.'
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

    parser.add_argument(
        FLAG_FOR_UNENCRYPTED_SERVERS,
        dest='send_token_unencrypted_to',
        default=[],
        action='append',
        type=_unencrypted_server,
        metavar='SERVER',
        help=(
            'Also load files that your Moodle lists at SERVER, for example files.uni.example, although this server has'
            + ' no encryption. Dangerous: the key to your account (the token) is sent there, and others in the same'
            + ' network could read it. Can be given several times. To allow a server for good, use'
            + ' send_token_unencrypted_to in config.json.'
        ),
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
        help='Launch the graphical user interface.'
        + ('' if is_packaged() else ' Requires PySide6 (install with: pip install moodle-dl[gui]).'),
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

    if opts.max_path_length_workaround and opts.path is not None:
        opts.path = PT.win_max_path_length_workaround(opts.path)

    use_command_line_run_options(opts)
    return opts


# --- called at the program invocation: -------------------------------------
def start_window_program():
    """
    For the program of a package that a double click starts. Without --path the window asks once for its folder and
    remembers it. Everything else is the same as `moodle-dl --gui`.
    """
    main(['--gui', *sys.argv[1:]], asks_for_folder=True)


def main(args=None, asks_for_folder: bool = False):
    replace_missing_output()
    tell_setup_that_moodle_dl_runs()
    arguments = sys.argv[1:] if args is None else args
    if CHECK_BROWSER_OPTION in arguments:
        from moodle_dl.gui.browser_check import run_browser_check

        run_browser_check(*arguments[arguments.index(CHECK_BROWSER_OPTION) + 1 :][:1])
    if TRY_UPDATE_OPTION in arguments:
        from moodle_dl.core.trial_of_an_update import run_trial

        run_trial(arguments[arguments.index(TRY_UPDATE_OPTION) + 1])
    ignore_programs_in_current_folder()
    is_gui = '--gui' in arguments
    try:
        _run_program(args, asks_for_folder)
    except SystemExit as exit_request:
        if isinstance(exit_request.__cause__, _UsageError) and is_output_lost(is_gui):
            usage_error = str(exit_request.__cause__)
            _report_failed_start(usage_error, usage_error, is_gui)
        raise
    except Exception as err:
        if not is_output_lost(is_gui):
            raise
        _report_failed_start(describe_error_with_type(err), describe_traceback(err), is_gui)
        sys.exit(1)


def _report_failed_start(reason: str, details: str, is_gui: bool) -> None:
    if path_of_log_file() is None and (folder := find_log_folder()) is not None:
        add_log_file(folder)
    logging.error('Moodle-DL could not start: %s', details)
    if is_gui:
        _show_failed_start(censor(reason))


def _show_failed_start(reason: str) -> None:
    try:
        from moodle_dl.gui.start_error import show_start_error

        show_start_error(reason, path_of_log_file())
    except Exception as err:
        logging.error('The window about the failed start could not open: %s', describe_traceback(err))
        if sys.platform == 'win32':
            import ctypes

            error_icon = 0x10
            ctypes.windll.user32.MessageBoxW(None, reason, 'Moodle-DL could not start', error_icon)


def _run_program(args, asks_for_folder: bool):
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    just_fix_windows_console()
    parser = get_parser()
    if asks_for_folder:
        parser.set_defaults(path=None)
    opts = post_process_opts(MoodleDlOpts(**vars(parser.parse_args(args))))
    if opts.moodle_moved_from is not None and (opts.gui or opts.path is None):
        parser.error('--moodle-moved-from does not work with the window. Run it once without --gui.')
    if opts.clean_quizzes_and_lessons and (opts.gui or opts.path is None):
        parser.error('--clean-quizzes-and-lessons does not work with the window. There, "Full scan..." offers it.')
    # The folder of the user can be missing, new or switched later, so its log never lies there.
    if is_output_lost(opts.gui) or opts.path is None:
        log_to_file_instead(opts)
    setup_logger(opts)
    if opts.path is None:
        _open_window(opts)

    config = ConfigHelper(opts)
    config_error = None
    if not opts.init:
        try:
            Session(opts, config).load_config()
            set_log_verbosity(opts)
        except ConfigHelper.NoConfigError as err_config:
            config_error = err_config
    log_environment(config.get_valid_yt_dlp_options())

    if opts.gui:
        if config_error is not None and config.is_present():
            logging.error('Error: %s', config_error)
        _open_window(opts)

    if opts.init:
        with _ending_if_stopped(_STOPPED_AFTER_SAVED_STEPS):
            init_config(config, opts)
        sys.exit(0)
    if config_error is not None:
        logging.error('Error: %s', config_error)
        if not config.is_present():
            logging.warning('You can create a configuration with the --init option')
        sys.exit(-1)

    try:
        session = Session(opts, config)
        try:
            # The lock lies in one of them.
            config.check_folders()
        except UnreadableSettingError as error:
            report_failed_run(get_all_notify_services(config), error)
            raise
        with run_lock(session):
            try:
                follow_moved_folder(session)
            except (UnclearFolderError, UnreadableDatabaseError) as error:
                report_failed_run(get_all_notify_services(config), error)
                raise
            if opts.moodle_moved_from is not None and not opts.new_token:
                note_former_address(session, opts.moodle_moved_from)
            choose_task(config, opts)
            logging.info('All done. Exiting..')
    except SystemExit:
        # Who ends the program has said why.
        raise
    except BaseException as base_err:  # pylint: disable=broad-except
        if opts.verbose or check_debug():
            logging.error(describe_traceback(base_err), extra={'exception': base_err})
        else:
            logging.error('Exception: %s', describe_error(base_err))

        logging.debug('Exception-Handling completed. Exiting...')

        sys.exit(1)


def _open_window(opts: MoodleDlOpts) -> NoReturn:
    try:
        from moodle_dl.gui import gui_main

        gui_main(opts)
    except ImportError as err:
        is_pyside_missing = isinstance(err, ModuleNotFoundError) and (err.name or '').startswith('PySide6')
        if is_packaged() or not is_pyside_missing:
            raise
        logging.error('PySide6 is required for the GUI. Install it with: pip install moodle-dl[gui]')
        sys.exit(1)
    sys.exit(0)
