import logging

from PySide6.QtWidgets import QPushButton

from moodle_dl.bundled_tools import find_ffmpeg, find_wrong_ffmpeg_location, is_ffmpeg_missing
from moodle_dl.config import ConfigHelper
from moodle_dl.error_text import describe_error
from moodle_dl.gui.open_link import open_link
from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.widgets.message import Message

_GUIDE = 'https://github.com/C0D3D3V/Moodle-DL/blob/main/docs/user/ffmpeg.md'


class FfmpegHint(Message):
    "Says that ffmpeg is missing, or that the place in config.json is wrong, as long as it is true."

    def __init__(self, config: ConfigHelper) -> None:
        super().__init__()
        self._config = config
        self.setObjectName('ffmpeg_hint')
        self.guide_btn = button('how_to_install_ffmpeg', self.tr('How to install ffmpeg'), 'globe')
        self.guide_btn.clicked.connect(lambda: open_link(_GUIDE))
        self.forget_btn = button('forget_ffmpeg_location', self.tr('Forget this place'), 'x')
        for hint_button in (self.guide_btn, self.forget_btn):
            self.add_button(hint_button)

    def show_problem(self, is_announced: bool) -> None:
        options = self._config.get_valid_yt_dlp_options()
        wrong_location = find_wrong_ffmpeg_location(options)
        if wrong_location is not None:
            text = self.tr('In config.json stands a place for ffmpeg, but nothing is there: {}.').format(wrong_location)
            self._show(text, 'info', self.forget_btn, is_announced)
        elif is_ffmpeg_missing(options):
            text = self.tr(
                'Videos are often saved in a lower quality, because the program ffmpeg is missing on this computer.'
                ' Install it, then start Moodle-DL again.'
            )
            self._show(text, 'info', self.guide_btn, is_announced)
        else:
            self.clear()

    def forget_location(self) -> QPushButton | None:
        "@return: The button of what the hint says now, if it has one"
        try:
            self._config.forget_ffmpeg_location()
        except OSError as error:
            logging.error('The place of ffmpeg could not be removed: %s', describe_error(error))
            self.show_failed_save(error)
            return self.forget_btn
        self.show_problem(is_announced=True)
        if not self.isHidden():
            return self.guide_btn
        found = find_ffmpeg(self._config.get_valid_yt_dlp_options()).program
        self._show(self.tr('Moodle-DL has found ffmpeg: {}').format(found), 'success', None, is_announced=True)
        return None

    def _show(self, text: str, level: str, shown_button: QPushButton | None, is_announced: bool) -> None:
        for hint_button in (self.guide_btn, self.forget_btn):
            hint_button.setVisible(hint_button is shown_button)
        self.show_text(text, level, is_announced)
