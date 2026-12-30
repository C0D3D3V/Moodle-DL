from moodle_dl.lost_output import replace_missing_output
from moodle_dl.part_for_videos import use_part_for_videos

# It imports yt_dlp, which may ask for the output.
replace_missing_output()
use_part_for_videos()

# It imports yt_dlp.
from moodle_dl.main import start_window_program  # noqa: E402

start_window_program()
