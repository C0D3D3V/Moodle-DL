from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.gui.dialogs.confirm import confirm
from moodle_dl.gui.dialogs.stored_files_dialog import StoredFilesDialog
from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.workers import FetchStoredFilesWorker
from moodle_dl.types import File


class DatabaseManagementDialog(StoredFilesDialog):
    """Files that are missing on the disk. Without their entry in the database, the next scan finds them again."""

    def __init__(self, config: ConfigHelper, opts, parent=None) -> None:
        super().__init__(
            config,
            opts,
            parent,
            self.tr('Missing files'),
            self.tr(
                'Moodle-DL downloaded these files before, but they are no longer in your folder. Select files to'
                ' download them again with the next scan.'
            ),
            button('', 'download', 'primary'),
        )

    def fetch_worker(self) -> FetchStoredFilesWorker:
        return FetchStoredFilesWorker(self.config, self.opts)

    def show_number_of_files(self, number: int) -> None:
        if number == 0:
            self.status_label.show_text(self.tr('No file is missing.'), 'success')
        else:
            self.status_label.show_text(self.tr('Missing files: {}').format(number), 'info')

    def action_text(self, selected_files: int) -> str:
        return self.tr('Download again ({})').format(selected_files)

    def confirm_and_do_action(self, files: list[File]) -> bool:
        if not confirm(
            self,
            self.tr('Download these files again?'),
            self.tr(
                'Selected files: {}. Their entries are deleted from the database, and the next scan finds the'
                ' files again.'
            ).format(len(files)),
            action=self.tr('Delete entries'),
            keep=self.tr('Cancel'),
        ):
            return False
        StateRecorder(self.config, self.opts).batch_delete_files_from_db(files)
        return True
