from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.gui.dialogs.confirm import confirm, tell


def ask_for_full_scan(parent: QWidget, config: ConfigHelper) -> bool:
    "Explains the full sync of the core. @return: True if the user wants to start it."
    translate = QCoreApplication.translate
    switched_off = config.switched_off_parts_of_a_full_sync()
    if switched_off == {'forums', 'calendars'}:
        tell(
            parent,
            translate('FullScan', 'There is nothing to read again'),
            translate(
                'FullScan',
                'A full scan reads old forum posts and calendar events again, but forums and calendars are switched'
                ' off. You find them under Courses, What to download.',
            ),
            is_warning=False,
        )
        return False

    paragraphs = [
        translate(
            'FullScan',
            'This reads all old forum posts and calendar events again and finds what an older version of Moodle-DL'
            ' missed. Once after an update is enough.',
        ),
        translate(
            'FullScan',
            'It can take some minutes. Everything else, also submissions and lessons, is read as in every scan.',
        ),
    ]
    if 'forums' in switched_off:
        paragraphs.append(translate('FullScan', 'Forums are switched off, so they are left out.'))
    if 'calendars' in switched_off:
        paragraphs.append(translate('FullScan', 'Calendars are switched off, so they are left out.'))
    return confirm(
        parent,
        translate('FullScan', 'Start a full scan?'),
        '\n\n'.join(paragraphs),
        action=translate('FullScan', 'Start full scan'),
        keep=translate('FullScan', 'Cancel'),
        icon='refresh-cw',
    )
