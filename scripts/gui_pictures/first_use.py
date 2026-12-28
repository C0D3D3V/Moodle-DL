"""The way of a student through the program, with a picture of each state. Import it after the environment is ready."""

import contextlib
import io
from pathlib import Path

from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QWidget

from gui_pictures import demo_site
from gui_pictures.camera import SECONDS_FOR_A_STEP, Camera
from moodle_dl.gui import gui_settings
from moodle_dl.gui.i18n import install_translators, set_language, size_text
from moodle_dl.gui.main_window import MainWindow
from moodle_dl.gui.theme import install_theme
from moodle_dl.gui.workers import AsyncWorker
from moodle_dl.types import MoodleDlOpts
from tests.conftest import make_opts

FONT, FONT_SIZE = 'Noto Sans', 10
WINDOW_SIZE = 960, 640
SHOWN_ADDRESS = 'https://moodle.nordhaven.example'


def make_pictures(out: Path, home: Path, all_dark: bool, any_font: bool) -> list[Path]:
    "@return: The files that were written to the folder `out`."
    # On Windows and macOS, no environment variable moves these settings away from the profile of the user.
    gui_settings.QSettings = lambda *_: QSettings(str(home / 'qt-settings.ini'), QSettings.Format.IniFormat)
    app = QApplication(['moodle-dl'])
    if FONT in QFontDatabase.families():
        app.setFont(QFont(FONT, FONT_SIZE))
    elif not any_font:
        raise SystemExit(f'Install the font {FONT}. With another font, all pictures would change.')
    set_language('en')
    install_translators(app)

    workdir = home / 'Moodle'
    workdir.mkdir()
    camera = Camera(app, install_theme(app), out, workdir, all_dark)
    with demo_site.running_demo_site() as site:
        opts = make_opts(workdir)
        window = MainWindow(opts)
        window.resize(*WINDOW_SIZE)
        window.show()
        try:
            # Moodle-DL prints the changes of each run.
            with contextlib.redirect_stdout(io.StringIO()):
                _FirstUse(camera, site, window, opts).run()
        finally:
            site.go_on()
            window.close()
            AsyncWorker.wait_for_running(SECONDS_FOR_A_STEP)
    return camera.pictures


class _FirstUse:
    "The steps build on each other, so their order matters."

    def __init__(self, camera: Camera, site: demo_site.DemoSite, window: MainWindow, opts: MoodleDlOpts) -> None:
        self.camera = camera
        self.site = site
        self.window = window
        self.opts = opts
        self.page = window.download_page

    def run(self) -> None:
        self.site.show_files(demo_site.FILES_OF_LAST_WEEK)
        self.log_in()
        self.choose_courses()
        self.choose_what_to_download()
        self.download_the_files_of_last_week()
        self.site.show_files(demo_site.FILES_OF_THIS_WEEK)
        self.scan_and_skip_files()
        self.download_the_new_files()
        self.camera.take_dialog(self.page.full_scan_btn.click, 'full-scan')
        self.look_at_missing_and_outdated_files()
        self.window.act_settings.trigger()
        self.camera.take(self.window, 'settings')
        self.turn_a_notification_on()

    def log_in(self) -> None:
        login = self.window.login_page
        login.url_input.setText(SHOWN_ADDRESS)
        login.username_input.setText(self.site.username)
        login.password_input.setText(self.site.password)
        self.camera.take(self.window, 'login')
        login.url_input.setText(self.site.base_url)
        login.login_btn.click()

    def choose_courses(self) -> None:
        self.camera.wait_until(lambda: self._find('course_2305') is not None, 'the courses')
        for course_id in (2291, 2305):
            self._find(f'course_{course_id}').setChecked(False)
        self.camera.take(self.window, 'courses')

        def leave_out_a_section(dialog: QDialog) -> None:
            dialog.load_sections_btn.click()
            self.camera.wait_until(lambda: dialog.findChild(QCheckBox, 'section_218404') is not None, 'the sections')
            dialog.findChild(QCheckBox, 'section_218404').setChecked(False)

        self.camera.take_dialog(self._find('course_options_2184').click, 'course-options', leave_out_a_section)

    def _find(self, object_name: str) -> QWidget | None:
        return self.window.findChild(QWidget, object_name)

    def choose_what_to_download(self) -> None:
        page = self.window.config_page
        page.tabs.setCurrentWidget(page.options_tab)
        for option in (page.opt_descriptions, page.opt_linked_files, page.opt_calendars, page.opt_forums):
            option.setChecked(True)
        self.camera.take(self.window, 'what-to-download')
        section = page.opt_submissions.parentWidget()
        top_of_section = section.mapTo(page.options_scroll.widget(), QPoint(0, 0)).y()
        page.options_scroll.verticalScrollBar().setValue(top_of_section)
        self.camera.take(self.window, 'seen-by-teachers')
        page.save_btn.click()

    def _wait_for_headline(self, headline: str) -> None:
        self.camera.wait_until(lambda: self.page.panel.headline.text() == headline, f'the headline "{headline}"')

    def _wait_for_the_end_of_the_run(self) -> None:
        self.camera.wait_until(self.page.scan_btn.isVisible, 'the end of the run')

    def download_the_files_of_last_week(self) -> None:
        self.window.act_download.trigger()
        self._wait_for_headline(f'{len(demo_site.FILES_OF_LAST_WEEK)} files to download')
        self.page.start_btn.click()
        self._wait_for_headline('All files are downloaded')
        self._wait_for_the_end_of_the_run()

    def scan_and_skip_files(self) -> None:
        self.page.scan_btn.click()
        self._wait_for_headline('9 files to download')
        self._tick(demo_site.OLD_EXAM)
        self.page.skip_bar.always_skip_btn.click()
        self.camera.take(self.window, 'found-files', also_dark=True)
        self._tick(demo_site.RECORDING)
        self.camera.take(self.window, 'ticked-file')
        self._tick(demo_site.RECORDING, is_ticked=False)

    def _tick(self, file: demo_site.Material, is_ticked: bool = True) -> None:
        model = self.page.table_view.model()
        names = [model.index(row, model.COL_FILENAME).data() for row in range(model.rowCount())]
        tick = model.index(names.index(file.filename), model.COL_SELECT)
        state = Qt.CheckState.Checked if is_ticked else Qt.CheckState.Unchecked
        model.setData(tick, state, Qt.ItemDataRole.CheckStateRole)

    def download_the_new_files(self) -> None:
        # Multiples of a download step, because Moodle-DL counts only whole steps.
        bytes_of_recording = 270 * self.opts.download_chunk_size
        bytes_of_slides = 40 * self.opts.download_chunk_size
        self.site.hold(demo_site.RECORDING, bytes_of_recording)
        self.site.hold(demo_site.SUPPLY, bytes_of_slides)
        self.site.refuse(demo_site.ASSIGNMENT)
        # Both files that stand still take the two places, so all files behind them wait.
        self.opts.max_parallel_downloads = 2
        self.page.start_btn.click()

        done = (demo_site.SOLUTIONS.changed(), demo_site.LECTURE_12, demo_site.EXERCISES)
        loaded_bytes = sum(file.size_bytes for file in done) + bytes_of_recording + bytes_of_slides
        self._wait_for_headline(f'Downloading, {len(done)} of 8 files done')
        self.camera.wait_until(
            lambda: self.page.stats_label.text().startswith(size_text(loaded_bytes)), 'the files that stand still'
        )
        self.camera.take(self.window, 'downloading')

        self.camera.close_dialog(self.site.go_on)
        self._wait_for_the_end_of_the_run()
        self.camera.take(self.window, 'failed-file')

    def look_at_missing_and_outdated_files(self) -> None:
        for file in (demo_site.LECTURE_11, demo_site.SLIDES):
            for path in Path(self.opts.path).rglob(file.filename):
                path.unlink()

        def tick_first_file(dialog: QDialog) -> None:
            self.camera.wait_until(lambda: dialog.tree.topLevelItemCount() > 0, 'the list of files')
            dialog.tree.topLevelItem(0).child(0).setCheckState(0, Qt.CheckState.Checked)

        self.camera.take_dialog(self.window.act_missing_files.trigger, 'missing-files', tick_first_file)
        self.camera.take_dialog(self.window.act_old_files.trigger, 'outdated-copies', tick_first_file)

    def turn_a_notification_on(self) -> None:
        "Only after the last download, because each one would send a message."
        page = self.window.notifications_page
        self.window.act_notifications.trigger()
        page.ntfy.topic_input.setText('robin_moodle_updates')
        page.ntfy.save_btn.click()
        self.camera.take(self.window, 'notifications')
