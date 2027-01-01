"""What the command line does if the folder of Moodle-DL lies in another place than before."""

import logging
import sqlite3
import sys

from moodle_dl.cli.prompts import Cutie
from moodle_dl.core.moved_folder import Move, MoveKind, UnreadableDatabaseError, find_move, follow
from moodle_dl.core.session import Session


class UnclearFolderError(RuntimeError):
    "The run would use files of another folder, and only the user knows whether he wants that."


def follow_moved_folder(session: Session) -> None:
    """
    Before anything reads the database. The caller holds the lock of the run.
    @raise UnclearFolderError: Nobody can answer, or the user does not want to decide now. Nothing was changed.
    @raise UnreadableDatabaseError: Nobody knows whose files the run would use. Nothing was changed.
    """
    try:
        move = find_move(session)
    except UnreadableDatabaseError:
        raise
    except sqlite3.Error as error:
        # Who needs the database reports it.
        logging.debug('The paths in the database were not checked: %s', error)
        return
    if move is None:
        return
    if move.kind is not MoveKind.CLEAR:
        text = _describe(move)
        if not _can_ask():
            if move.can_wait:
                logging.warning(text)
                return
            raise UnclearFolderError(f'{text} Start Moodle-DL once in a terminal or in its window to answer that.')
        logging.warning(text)
        if not Cutie.prompt_yes_or_no('Go on with the files in this folder?'):
            if move.can_wait:
                return
            raise UnclearFolderError('Moodle-DL has not started, because it is not clear which files it should use.')
    if not follow(session, move):
        follow_moved_folder(session)
        return
    if move.is_another_place:
        logging.info('Your folder is in another place now. Moodle-DL has adjusted to that, your files are unchanged.')


def _can_ask() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _describe(move: Move) -> str:
    if move.kind is MoveKind.TWO_PLACES:
        return (
            f'Your files are in two places: in {move.old_folder} and in this folder, {move.new_folder}. Nothing has'
            ' been changed yet. If Moodle-DL goes on with the files in this folder, those in the other one stay as they'
            ' are.'
        )
    return (
        f'Many files are not in this folder. Moodle-DL finds {move.found_files} of {move.listed_files} files here.'
        ' Nothing has been changed yet. If you have moved the folder only in part, move the rest too.'
    )
