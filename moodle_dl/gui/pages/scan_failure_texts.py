"What the page Download says about a scan that did not work."

import os

from PySide6.QtCore import QCoreApplication

from moodle_dl.config import ConfigHelper
from moodle_dl.config_reading import UnreadableSettingError
from moodle_dl.failures import ArchiveNotMovedError, RunFailureKind, classify_failed_run, find_folder_of_problem
from moodle_dl.gui.pages.chosen_courses_texts import advise_to_choose_courses
from moodle_dl.gui.widgets.unreadable_settings_texts import explain_unreadable_settings


def explain_failed_scan(error: BaseException, config: ConfigHelper) -> str:
    "What happened and what the user can do. Not for an expired login, which has a message with a button of its own."
    if isinstance(error, ConfigHelper.NoConfigError):
        return QCoreApplication.translate(
            'FailedScan',
            'Moodle-DL can not read your settings. Scan again. If it keeps happening, log out and log in again.',
        )
    if isinstance(error, UnreadableSettingError):
        return explain_unreadable_settings(error.keys)
    kinds = RunFailureKind
    unexpected = QCoreApplication.translate(
        'FailedScan',
        'Something unexpected happened. Scan again. If it keeps happening, restart Moodle-DL.',
    )
    texts = {
        kinds.CONNECTION: QCoreApplication.translate(
            'FailedScan',
            'Moodle-DL could not reach your Moodle. Check your internet connection and scan again. If Moodle does not'
            ' open in your browser either, try again later.',
        ),
        kinds.MOODLE_PROBLEM: QCoreApplication.translate(
            'FailedScan', 'Your Moodle has a problem at the moment. Scan again later.'
        ),
        kinds.MAINTENANCE: QCoreApplication.translate(
            'FailedScan', 'Your Moodle is under maintenance. Scan again later.'
        ),
        kinds.CERTIFICATE: QCoreApplication.translate(
            'FailedScan',
            'The certificate of your Moodle is not valid. Check the date and the time of this computer and scan again.'
            ' If your browser warns you about Moodle too, try again later.',
        ),
        kinds.APP_ACCESS: QCoreApplication.translate(
            'FailedScan',
            'Your Moodle does not let Moodle-DL in at the moment. Scan again later. If this stays, ask the support of'
            ' your university whether the Moodle app is allowed.',
        ),
        kinds.BROWSER: QCoreApplication.translate(
            'FailedScan',
            'Moodle wants something from you first, for example a new password. Log in to Moodle in your browser and do'
            ' what it asks for. Then scan again.',
        ),
        kinds.DISK_FULL: QCoreApplication.translate(
            'FailedScan', 'The disk with the folder {} is full. Free up space, then scan again.'
        ),
        kinds.NOT_WRITABLE: QCoreApplication.translate(
            'FailedScan',
            'Moodle-DL may not write to the folder {}. Check the rights of the folder and of the files in it, then scan'
            ' again.',
        ),
        kinds.DATABASE: QCoreApplication.translate(
            'FailedScan',
            'Moodle-DL can not read its database, the list of what it has already downloaded. Scan again. If it keeps'
            ' happening, restart the computer.',
        ),
        kinds.CHOICE_OF_COURSES: advise_to_choose_courses(),
    }
    kind = classify_failed_run(error)
    text = texts.get(kind, unexpected)
    if kind in (kinds.DISK_FULL, kinds.NOT_WRITABLE):
        folder = find_folder_of_problem(error, *config.get_folders_for_a_message())
        text = text.format(os.path.abspath(folder))
    if isinstance(error, ArchiveNotMovedError):
        not_moved = QCoreApplication.translate(
            'FailedScan',
            'Your files do not have the new address yet. Nothing was changed, and you stay logged in.',
        )
        return f'{not_moved} {text}'
    return text
