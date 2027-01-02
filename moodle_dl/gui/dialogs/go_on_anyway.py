"""For a drive without locks, where Moodle-DL can look as if it was still running after a crash."""

import logging

from PySide6.QtCore import QCoreApplication, SignalInstance
from PySide6.QtWidgets import QPushButton, QWidget

from moodle_dl.core.run_lock import RunLockedError, check_that_no_run_is_going_on
from moodle_dl.core.session import Session
from moodle_dl.error_text import describe_error
from moodle_dl.file_lock import LeftoverFile
from moodle_dl.gui.dialogs.confirm import confirm
from moodle_dl.gui.widgets.forms import button


class CanNotGoOnError(Exception):
    "Says why. The user can try it again."


def describe_another_run(doubt: str) -> str:
    "@param doubt: From doubt_about_the_other_run(), or why the user can not go on"
    text = QCoreApplication.translate(
        'GoOnAnyway',
        'Moodle-DL is working in this folder right now. Try again when it has finished. Nothing was changed.',
    )
    return f'{text} {doubt}'.strip()


def doubt_about_the_other_run(error: RunLockedError) -> str:
    "@return: Empty if the other run surely works"
    if error.leftover is not None:
        return _text_after_a_crash()
    if error.is_of_another_user:
        return QCoreApplication.translate(
            'GoOnAnyway',
            'It was started by another user of this computer or drive. That can also be a run in the background. This'
            ' window can not see whether it is still working there. Whoever set it up can end it.',
        )
    return ''


def _text_after_a_crash() -> str:
    return QCoreApplication.translate(
        'GoOnAnyway',
        'Was Moodle-DL or the computer stopped suddenly before? Then it may only look as if it was still running.',
    )


def go_on_anyway_button() -> QPushButton:
    "Only for a RunLockedError with a leftover"
    go_on_btn = button('go_on_anyway', QCoreApplication.translate('GoOnAnyway', 'Go on anyway...'))
    go_on_btn.setAccessibleDescription(_text_after_a_crash())
    return go_on_btn


def make_folder_free(parent: QWidget, session: Session, keep: str, withdrawn_by: SignalInstance | None = None) -> bool:
    """
    Asks the user whether nobody works in the folder any more.
    @param keep: The button that changes nothing
    @param withdrawn_by: Closes the question, because the folder is free by itself
    @return: False if he does not want it. Otherwise look again: another run can have begun in the meantime.
    @raise CanNotGoOnError: The folder is not free
    """
    try:
        leftover = _find_leftover(session)
        if leftover is None:
            return True
        if not _is_user_sure(parent, keep, withdrawn_by):
            return False
        is_removed = leftover.remove()
    except OSError as error:
        logging.error('The folder could not be made free: %s', describe_error(error))
        raise CanNotGoOnError(
            QCoreApplication.translate(
                'GoOnAnyway',
                'Moodle-DL can not go on yet. Maybe another window is using the folder at this moment, the drive can'
                ' not be reached, or you may not change anything in this folder. Try again in a moment.',
            )
        ) from error
    if not is_removed:
        raise CanNotGoOnError(
            QCoreApplication.translate(
                'GoOnAnyway',
                'In the meantime, Moodle-DL seems to have started again somewhere else. Look there first.',
            )
        )
    return True


def _find_leftover(session: Session) -> LeftoverFile | None:
    try:
        check_that_no_run_is_going_on(session)
    except RunLockedError as error:
        return error.leftover
    return None


def _is_user_sure(parent: QWidget, keep: str, withdrawn_by: SignalInstance | None) -> bool:
    translate = QCoreApplication.translate
    return confirm(
        parent,
        translate('GoOnAnyway', 'Go on anyway?'),
        translate(
            'GoOnAnyway',
            'Look first whether Moodle-DL is still open in another window, in a terminal or on another computer'
            ' that uses this folder. If it still works there, files can be saved twice.',
        ),
        action=translate('GoOnAnyway', 'Go on'),
        keep=keep,
        is_dangerous=True,
        withdrawn_by=withdrawn_by,
    )
