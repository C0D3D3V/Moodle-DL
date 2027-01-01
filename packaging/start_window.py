import faulthandler
import os

# The test of the packages sets it (double_clicks.py), because a window that hangs can not say where.
# Removed, because a program that the window starts from itself would write into the same file.
if file_for_stacks := os.environ.pop('MOODLE_DL_FILE_FOR_STACKS', None):
    faulthandler.dump_traceback_later(2, repeat=True, file=open(file_for_stacks, 'w', encoding='utf-8'))

from moodle_dl.lost_output import replace_missing_output  # noqa: E402
from moodle_dl.part_for_videos import use_part_for_videos  # noqa: E402

# It imports yt_dlp, which may ask for the output.
replace_missing_output()
use_part_for_videos()

# It imports yt_dlp.
from moodle_dl.main import start_window_program  # noqa: E402

start_window_program()
