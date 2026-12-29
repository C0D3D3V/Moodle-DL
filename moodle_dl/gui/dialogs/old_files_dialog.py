from moodle_dl.config import ConfigHelper
from moodle_dl.core.archive import delete_old_files, load_old_files
from moodle_dl.core.session import Session
from moodle_dl.gui.dialogs.confirm import confirm
from moodle_dl.gui.dialogs.stored_files_dialog import StoredFilesDialog
from moodle_dl.gui.widgets.forms import button
from moodle_dl.types import File


class OldFilesDialog(StoredFilesDialog):
    """Old versions of files that are still on the disk."""

    load_files = staticmethod(load_old_files)

    def __init__(self, config: ConfigHelper, opts, parent=None) -> None:
        # Of the last deletion
        self._kept_files = 0
        super().__init__(
            config,
            opts,
            parent,
            self.tr('Outdated copies'),
            self.tr(
                'A newer version replaced these files. Moodle-DL kept the outdated copies. You can delete them to free'
                ' up space.'
            ),
            button('delete', '', 'trash-2', 'danger'),
        )

    def show_number_of_files(self, number: int) -> None:
        if self._kept_files > 0:
            self.status_label.show_text(
                self.tr('Not deleted: {}. The log has the reasons.').format(self._kept_files), 'warning'
            )
            self._kept_files = 0
        elif number == 0:
            self.status_label.show_text(self.tr('There are no outdated copies.'), 'success')
        else:
            self.status_label.show_text(self.tr('Outdated copies: {}').format(number), 'info')

    def action_text(self, ticked_files: int) -> str:
        return self.tr('Delete ({})').format(ticked_files)

    def confirm_action(self, number_of_files: int) -> bool:
        return confirm(
            self,
            self.tr('Delete these outdated copies?'),
            self.tr('Ticked files: {}. They are deleted from your disk. You cannot undo this.').format(number_of_files),
            action=self.tr('Delete files'),
            keep=self.tr('Cancel'),
            icon='trash-2',
            is_dangerous=True,
        )

    def do_action(self, session: Session, files: list[File]) -> None:
        result = delete_old_files(session, files)
        self._kept_files = result.kept_files
