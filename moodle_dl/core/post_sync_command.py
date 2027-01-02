"""
The command in post_sync_command runs after each run that brought changes, and gets the list of them as JSON. The files
are saved before, so whatever happens to it never fails the run.
"""

import json
import logging
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from moodle_dl.censoring import censor
from moodle_dl.config import ConfigHelper
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.downloader.program_run import ProgramNotStartedError, ProgramRun, split_command
from moodle_dl.error_text import describe_error, describe_traceback
from moodle_dl.failures import CommandFailureKind, PostSyncCommandError
from moodle_dl.types import Course, File
from moodle_dl.utils import PathTools as PT

# Other runs have to wait for the command, also those of cron.
_LIMIT_SECONDS = 60 * 60
# It must not push everything else out of the log file.
_MAX_LOGGED_LINES = 2000
_LONGEST_LAST_LINE = 200
_LONGEST_SHORT_NAME = 40
_ENDINGS_OF_SCRIPTS = ('.sh', '.bash', '.py', '.ps1', '.bat', '.cmd')
# Control characters, those that turn the direction of the text, and halves of characters
_UNWANTED_CHARACTERS = re.compile('[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069\ud800-\udfff]')
# Of the JSON. It only grows if a field changes its meaning or goes.
_VERSION = 1


@dataclass(frozen=True)
class PostSyncCommand:
    program: str
    arguments: tuple[str, ...]
    # Of the script or the program. No other argument, because one can be a password.
    name: str

    @property
    def short_name(self) -> str:
        if len(self.name) <= _LONGEST_SHORT_NAME:
            return self.name
        half = (_LONGEST_SHORT_NAME - 3) // 2
        return f'{self.name[:half]}...{self.name[-half:]}'


@dataclass(frozen=True)
class CommandResult:
    # Empty if the entry in config.json is wrong
    name: str
    failure: PostSyncCommandError | None = None
    is_stopped: bool = False


class _CommandStoppedError(Exception):
    pass


class _TimeLimitError(Exception):
    pass


def read_post_sync_command(config: ConfigHelper) -> PostSyncCommand | None:
    """
    @return: None if there is none
    @raise PostSyncCommandError: The entry is wrong.
    """
    entry = config.get_post_sync_command()
    if entry is None:
        return None
    try:
        words = split_command(entry) if isinstance(entry, str) else []
    except ValueError:
        words = []
    if not words or not words[0] or '\0' in entry:
        raise PostSyncCommandError(CommandFailureKind.WRONG_ENTRY)
    program, *arguments = words
    return PostSyncCommand(program, tuple(arguments), _find_name(program, arguments, _folder_of(config)))


def _find_name(program: str, arguments: list[str], folder: str) -> str:
    script = next(
        (
            argument
            for argument in arguments
            if not argument.startswith('-')
            and argument.lower().endswith(_ENDINGS_OF_SCRIPTS)
            and os.path.isfile(os.path.join(folder, argument))
        ),
        program,
    )
    return _readable(os.path.basename(script)) or '?'


def _readable(text: str) -> str:
    return ' '.join(_UNWANTED_CHARACTERS.sub(' ', censor(text)).split())


def _folder_of(config: ConfigHelper) -> str:
    return PT.absolute_path(config.get_download_path())


def will_run_after_a_download(session: Session) -> PostSyncCommand | None:
    "@return: None also if the entry is wrong, because that is told after the download"
    if session.opts.without_downloading_files:
        return None
    try:
        return read_post_sync_command(session.config)
    except PostSyncCommandError:
        return None


def run_post_sync_command(
    session: Session, changes: list[Course], control: RunControl, is_left: Callable[[], bool] = lambda: False
) -> CommandResult | None:
    """
    Blocks until the command has ended, so call it with the lock of the run. Apart from Ctrl+C, it raises nothing.
    @param changes: Those of send_news()
    @param is_left: Whether nobody waits for the run any more. Then the command is ended, or does not start.
    @return: None if no command ran
    """
    if session.opts.without_downloading_files or not changes:
        return None
    name = ''
    try:
        command = read_post_sync_command(session.config)
        if command is None:
            return None
        list_of_changes = build_list_of_changes(session.config, changes)
        if not list_of_changes['changes']:
            return None
        name = command.short_name
        is_stopped = control.start_command(name)
        _run(command, _folder_of(session.config), list_of_changes, lambda: is_left() or is_stopped())
    except _CommandStoppedError:
        logging.info('The command %s was stopped', name)
        return CommandResult(name, is_stopped=True)
    except PostSyncCommandError as error:
        logging.error('%s', error)
        return CommandResult(name, failure=error)
    except Exception as error:
        failure = PostSyncCommandError(CommandFailureKind.NOT_STARTED, name)
        logging.error('%s (%s)', failure, describe_error(error))
        logging.debug(describe_traceback(error))
        return CommandResult(name, failure=failure)
    logging.info('The command %s has run', name)
    return CommandResult(name)


def build_list_of_changes(config: ConfigHelper, courses: list[Course]) -> dict[str, Any]:
    "Without any address, because one can contain a key."
    return {
        'version': _VERSION,
        'folder': _folder_of(config),
        'changes': [
            change
            for course in courses
            for file in course.files
            if (change := _describe_change(file, course.id, config.get_name_of_course(course.id, course.fullname)))
        ],
    }


def _describe_change(stored_file: File, course_id: int, course_name: str) -> dict[str, Any] | None:
    "@return: None for an entry without a file on the disk"
    file = stored_file.new_file or stored_file
    if not file.saved_to:
        return None
    path = PT.absolute_path(file.saved_to)
    former_path = PT.absolute_path(stored_file.saved_to) if stored_file.saved_to else path
    change = {'state': 'new', 'course': {'id': course_id, 'name': course_name}, 'path': path}
    if stored_file.modified:
        change['state'] = 'changed'
        if former_path != path and os.path.exists(former_path):
            change['old_copy'] = former_path
    elif stored_file.moved:
        change['state'] = 'moved'
        if former_path != path:
            change['old_path'] = former_path
    elif stored_file.deleted:
        change['state'] = 'deleted'
    return change


def _run(command: PostSyncCommand, folder: str, list_of_changes: dict, should_stop: Callable[[], bool]) -> None:
    name = command.short_name
    arguments = [_find_program(command, folder), *command.arguments]
    last_moment = time.monotonic() + _LIMIT_SECONDS

    def look_after(_process_id: int) -> None:
        if should_stop():
            raise _CommandStoppedError
        if time.monotonic() >= last_moment:
            raise _TimeLimitError

    if should_stop():
        raise _CommandStoppedError
    logging.info('Starting the command %s from config.json...', name)
    program = ProgramRun(name, logging.getLogger(), _MAX_LOGGED_LINES)
    failure_kind = None
    # Not a pipe: a command that never reads would block it.
    with tempfile.TemporaryFile() as stdin:
        # Only ASCII, so neither a code page of Windows nor an invalid name can damage it.
        stdin.write(json.dumps(list_of_changes, ensure_ascii=True).encode('ascii'))
        stdin.seek(0)
        exit_status = 0
        try:
            exit_status = program.run(arguments, folder, look_after, stdin)
        except ProgramNotStartedError as error:
            logging.warning('%s could not be started: %s', name, error)
            failure_kind = CommandFailureKind.NOT_STARTED
        except _TimeLimitError:
            failure_kind = CommandFailureKind.TIME_LIMIT
    if exit_status != 0:
        failure_kind = CommandFailureKind.KILLED if exit_status < 0 else CommandFailureKind.EXIT_STATUS
    if failure_kind is None:
        return
    last_lines = program.last_lines
    if last_lines:
        # No error, because Sentry would get the foreign text with it.
        logging.warning('Last output of %s:\n%s', name, '\n'.join(last_lines))
    raise PostSyncCommandError(failure_kind, name, exit_status, _last_readable_line(last_lines))


def _last_readable_line(lines: list[str]) -> str:
    line = next((line for line in map(_readable, reversed(lines)) if line), '')
    return line if len(line) <= _LONGEST_LAST_LINE else line[:_LONGEST_LAST_LINE] + '...'


def _find_program(command: PostSyncCommand, folder: str) -> str:
    "A path that is not complete starts in the download folder, because the command runs there."
    program = command.program
    has_folder = bool(os.path.dirname(program))
    if has_folder:
        program = os.path.join(folder, program)
    path = shutil.which(program)
    if path is not None:
        return os.path.abspath(path)
    if has_folder and os.path.isfile(program):
        logging.warning('%s is there, but the system does not allow to run it as a program', command.short_name)
        raise PostSyncCommandError(CommandFailureKind.NOT_STARTED, command.short_name)
    raise PostSyncCommandError(CommandFailureKind.NOT_FOUND, command.short_name)
