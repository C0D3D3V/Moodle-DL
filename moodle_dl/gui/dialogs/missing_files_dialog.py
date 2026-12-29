from moodle_dl.config import ConfigHelper
from moodle_dl.database import StateRecorder
from moodle_dl.gui.dialogs.confirm import confirm
from moodle_dl.gui.dialogs.stored_files_dialog import StoredFilesDialog
from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.workers import FetchStoredFilesWorker
from moodle_dl.types import File


class MissingFilesDialog(StoredFilesDialog):
    """Files that are missing on the disk. Without their entry in the database, the next scan finds them again."""

    def __init__(self, config: ConfigHelper, opts, parent=None) -> None:
        super().__init__(
            config,
            opts,
            parent,
            self.tr('Missing files'),
            self.tr(
                'Moodle-DL downloaded these files before, but they are no longer in your folder. Tick files to'
                ' download them again with the next scan.'
            ),
            button('download_again', '', 'download', 'primary'),
        )

    def fetch_worker(self) -> FetchStoredFilesWorker:
        return FetchStoredFilesWorker(self.config, self.opts)

    def show_number_of_files(self, number: int) -> None:
        if number == 0:
            self.status_label.show_text(self.tr('No file is missing.'), 'success')
        else:
            self.status_label.show_text(self.tr('Missing files: {}').format(number), 'info')

    def action_text(self, ticked_files: int) -> str:
        return self.tr('Download again ({})').format(ticked_files)

    def confirm_action(self, number_of_files: int) -> bool:
        return confirm(
            self,
            self.tr('Download these files again?'),
            self.tr('Ticked files: {}. The next scan finds them again.').format(number_of_files),
            action=self.tr('Download again'),
            keep=self.tr('Cancel'),
            icon='download',
        )

    def do_action(self, files: list[File]) -> None:
        StateRecorder(self.config, self.opts).batch_delete_files_from_db(files)
