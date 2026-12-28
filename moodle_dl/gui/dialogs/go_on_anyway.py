"""For a drive without locks, where Moodle-DL can look as if it was still running after a crash."""

from PySide6.QtCore import QCoreApplication, SignalInstance
from PySide6.QtWidgets import QPushButton, QWidget

from moodle_dl.core.run_lock import RunLockedError, check_that_no_run_is_going_on
from moodle_dl.core.session import Session
from moodle_dl.gui.dialogs.confirm import confirm
from moodle_dl.gui.widgets.forms import button


def reason_to_go_on_anyway() -> str:
    return QCoreApplication.translate(
        'GoOnAnyway',
        'Was Moodle-DL or the computer stopped suddenly before? Then it may only look as if it was still running.',
    )


def go_on_anyway_button() -> QPushButton:
    "Only for a RunLockedError with a leftover"
    go_on_btn = button('go_on_anyway', QCoreApplication.translate('GoOnAnyway', 'Go on anyway...'))
    go_on_btn.setAccessibleDescription(reason_to_go_on_anyway())
    return go_on_btn


def make_folder_free(parent: QWidget, session: Session, keep: str, withdrawn_by: SignalInstance | None = None) -> bool:
    """
    Asks the user whether nobody works in the folder any more.
    @param keep: The button that changes nothing
    @param withdrawn_by: Closes the question, because the folder is free by itself
    @return: False if he does not want it. Otherwise look again: another run can have begun in the meantime.
    @raise OSError: The leftover can not be removed, for example because it belongs to another user
    """
    translate = QCoreApplication.translate
    try:
        check_that_no_run_is_going_on(session)
    except RunLockedError as error:
        if error.leftover is None:
            return True
        if not confirm(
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
        ):
            return False
        error.leftover.remove()
    return True


def text_for_a_leftover_of_somebody_else() -> str:
    return QCoreApplication.translate(
        'GoOnAnyway',
        'Moodle-DL may not go on here: another user of this computer or drive has started it. Ask this person to end'
        ' it.',
    )
