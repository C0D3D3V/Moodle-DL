from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.gui.dialogs.confirm import confirm
from moodle_dl.gui.dialogs.stored_files_dialog import StoredFilesDialog
from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.workers import FetchOldFilesWorker
from moodle_dl.old_files import delete_old_files
from moodle_dl.types import File


class OldFilesDialog(StoredFilesDialog):
    """Old versions of files that are still on the disk."""

    def __init__(self, config: ConfigHelper, opts, parent=None) -> None:
        # Of the last deletion
        self._kept_files = 0
        super().__init__(
            config,
            opts,
            parent,
            self.tr('Outdated copies'),
            self.tr(
                'A newer version replaced these files. Moodle-DL kept the old copies. You can delete them to free up'
                ' space.'
            ),
            button('', 'trash-2', 'danger'),
        )

    def fetch_worker(self) -> FetchOldFilesWorker:
        return FetchOldFilesWorker(self.config, self.opts)

    def show_number_of_files(self, number: int) -> None:
        if self._kept_files > 0:
            self.status_label.show_text(
                self.tr('{} file(s) were not deleted. The log has the reasons.').format(self._kept_files), 'warning'
            )
            self._kept_files = 0
        elif number == 0:
            self.status_label.show_text(self.tr('There are no old copies.'), 'success')
        else:
            self.status_label.show_text(self.tr('Old copies: {}').format(number), 'info')

    def action_text(self, selected_files: int) -> str:
        return self.tr('Delete selected ({})').format(selected_files)

    def confirm_and_do_action(self, files: list[File]) -> bool:
        if not confirm(
            self,
            self.tr('Delete these old copies?'),
            self.tr('Selected files: {}. They are deleted from your disk. You cannot undo this.').format(len(files)),
            action=self.tr('Delete files'),
            keep=self.tr('Cancel'),
            is_dangerous=True,
        ):
            return False
        result = delete_old_files(StateRecorder(self.config, self.opts), files)
        self._kept_files = result.kept_files
        return True
