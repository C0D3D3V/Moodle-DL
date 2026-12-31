from PySide6.QtCore import Signal

from moodle_dl.gui.i18n import key_text
from moodle_dl.gui.theme import ICON_IN_A_BAR, SPACE, SPACE_SMALL, set_kind
from moodle_dl.gui.widgets.file_table import SELECT_ALL_KEY
from moodle_dl.gui.widgets.forms import button, text_label
from moodle_dl.gui.widgets.text_with_buttons import TextWithButtons


class SkipBar(TextWithButtons):
    "Says what a tick in the list of found files does, and has the actions for the ticked files."

    skip_this_time = Signal()
    always_skip = Signal()

    def __init__(self) -> None:
        super().__init__(ICON_IN_A_BAR, (SPACE, SPACE_SMALL, SPACE, SPACE_SMALL))
        set_kind(self, 'selection')
        self.set_icon('list-checks', 'ink')
        self.hint = text_label('')
        self.texts.addWidget(self.hint)
        self.skip_btn = button('skip_ticked_files', self.tr('Skip this time'), 'skip-forward')
        self.skip_btn.clicked.connect(self.skip_this_time)
        self.always_skip_btn = button('always_skip_ticked_files', self.tr('Always skip'), 'ban')
        self.always_skip_btn.clicked.connect(self.always_skip)
        all_files = self.tr('{} ticks all files.').format(key_text(SELECT_ALL_KEY))
        for skip_button, explanation in (
            (self.skip_btn, self.tr('The next scan shows the file again.')),
            (
                self.always_skip_btn,
                self.tr(
                    'The file is never downloaded, until you stop that with the arrow in front of it, or with Space.'
                ),
            ),
        ):
            skip_button.setToolTip(f'{explanation} {all_files}')
            skip_button.setAccessibleDescription(f'{explanation} {all_files}')
            self.add_button(skip_button)

    def show_counts(self, ticked: int, always_skipped: int, moved: int, total: int) -> None:
        self.hint.setText(self._hint_text(ticked, always_skipped, moved, total))
        # The list must not move below the mouse when a file is ticked.
        self.hint.keep_room_for([self._hint_text(number, always_skipped, moved, total) for number in (0, 1, total)])
        for skip_button in (self.skip_btn, self.always_skip_btn):
            skip_button.setEnabled(ticked > 0)

    def _hint_text(self, ticked: int, always_skipped: int, moved: int, total: int) -> str:
        are_only_moved = bool(moved) and moved == total
        if ticked == 1 and are_only_moved:
            return self.tr('1 file is ticked. Choose: skip it only this time, or always. Otherwise it is moved.')
        if ticked and are_only_moved:
            return self.tr(
                '{} files are ticked. Choose: skip them only this time, or always. Otherwise they are moved.'
            ).format(ticked)
        if ticked == 1:
            return self.tr('1 file is ticked. Choose: skip it only this time, or always. Otherwise it is downloaded.')
        if ticked:
            return self.tr(
                '{} files are ticked. Choose: skip them only this time, or always. Otherwise they are downloaded.'
            ).format(ticked)
        if always_skipped and always_skipped == total:
            return self.tr('All files in this list are always skipped. The arrow in front of a file stops that.')
        if always_skipped and are_only_moved:
            return self.tr('All files will be moved, except the crossed out ones. Tick the ones you want to skip.')
        if always_skipped:
            return self.tr('All files will be downloaded, except the crossed out ones. Tick the ones you want to skip.')
        if are_only_moved:
            return self.tr('All files in this list will be moved. Tick the ones you want to skip.')
        return self.tr('All files in this list will be downloaded. Tick the ones you want to skip.')
