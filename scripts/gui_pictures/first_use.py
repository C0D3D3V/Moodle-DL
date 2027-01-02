"""The way of a student through the program, with a picture of each state. Import it after the environment is ready."""

import contextlib
import dataclasses
import functools
import io
import types
import unittest.mock
from collections.abc import Callable, Collection, Iterator
from datetime import datetime
from pathlib import Path
from sqlite3 import DatabaseError

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QSettings, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QPushButton, QWidget

from gui_pictures import LARGE_FONT, PAGE_SIZES, SIZE_OF_DIALOGS, demo_site
from gui_pictures.camera import SECONDS_FOR_A_STEP, Camera, GuideCamera, PageCamera
from gui_pictures.components import sample_of_components
from moodle_dl import config_file
from moodle_dl.config_kinds import WrongValue
from moodle_dl.config_reading import UnreadableSettingError
from moodle_dl.config_schema import CONFIG, keys_of_permissions
from moodle_dl.core.errors import LoggedOutError
from moodle_dl.core.folder_choice import FolderState
from moodle_dl.core.improving_pages import ImprovementResult, OldPages
from moodle_dl.core.login import CheckedLogin, OldCookiesError
from moodle_dl.core.login_ways import LoginWay
from moodle_dl.core.moved_folder import Move, MoveKind
from moodle_dl.core.post_sync_command import CommandResult
from moodle_dl.core.public_courses import (
    ChosenPublicCourse,
    ChosenPublicCourses,
    CourseQuestion,
    CourseState,
    FoundCourse,
    ProblemOfAChosenCourse,
    SearchResult,
)
from moodle_dl.core.public_settings import IdentityProvider, TypeOfLogin
from moodle_dl.core.run_lock import RunLockedError, run_lock
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import FoundMoodle, SiteCheck, SiteCheckError, SiteCheckKind, parse_address
from moodle_dl.core.updates import NewProgram, UpdateError, UpdateProblem
from moodle_dl.core.web_login import WebAnswerProblem, start_web_login
from moodle_dl.database import StateRecorder
from moodle_dl.failures import (
    CommandFailureKind,
    ExpiredLoginError,
    LoginFailureKind,
    MovedMoodleError,
    PostSyncCommandError,
    UnencryptedMoodleError,
)
from moodle_dl.file_lock import FileLock, LeftoverFile
from moodle_dl.gui import desktop_window, gui_settings
from moodle_dl.gui import updates as gui_updates
from moodle_dl.gui.browser_check import BrowserFault
from moodle_dl.gui.desktop_window import DesktopWindow, tell_that_no_window_answers
from moodle_dl.gui.dialogs import go_on_anyway
from moodle_dl.gui.dialogs.full_scan import FullScanDialog
from moodle_dl.gui.dialogs.moved_folder import ask_about_move
from moodle_dl.gui.folder_memory import FolderMemory
from moodle_dl.gui.i18n import install_translators, size_text
from moodle_dl.gui.main_window import MainWindow
from moodle_dl.gui.one_window import Window, WindowOfAFolder
from moodle_dl.gui.pages import download_page, folder_page, login_in_built_in_browser
from moodle_dl.gui.pages.download_page import Phase
from moodle_dl.gui.pages.login_ways import SavedMoodleStep
from moodle_dl.gui.theme import DARK, LIGHT, high_contrast_colors, install_theme
from moodle_dl.gui.updates import Step
from moodle_dl.gui.widgets import command_after_download, ffmpeg_hint, updates_section
from moodle_dl.gui.widgets.info import InfoButton
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import AsyncWorker
from moodle_dl.left_out_courses import LeftOutCourse, Reason, whole_list_is_refused
from moodle_dl.moodle.login_guard import UnencryptedFileError
from moodle_dl.moodle.request_helper import RequestRejectedError
from moodle_dl.sqlite_transaction import transaction
from moodle_dl.switched_off import KEY_OF_THE_NOTE, OPEN_ATTEMPTS
from moodle_dl.types import MoodleDlOpts, TaskState
from tests.conftest import make_opts
from tests.gui.fake_browser import FakeWebLoginView

FONT, FONT_SIZE = 'Noto Sans', 10
WINDOW_SIZE = 960, 640
LARGE_FONT_FACTOR = 2
DAY_OF_THE_LAST_LOOK = datetime(2026, 12, 22)
NEW_VERSION = '99.0.0'
INSTALLED_VERSION_FOR_VIDEOS, NEW_VERSION_FOR_VIDEOS = '2026.11.14', '2026.12.12'
SHOWN_ADDRESS = 'https://moodle.nordhaven.example'


def high_contrast_system() -> QPalette:
    "Like the black high contrast theme of Windows."
    system = QPalette()
    for role, color in {
        QPalette.ColorRole.Window: '#000000',
        QPalette.ColorRole.WindowText: '#ffffff',
        QPalette.ColorRole.Highlight: '#1aebff',
        QPalette.ColorRole.HighlightedText: '#000000',
    }.items():
        system.setColor(role, QColor(color))
    return system


def make_pictures(out: Path, home: Path, all_dark: bool, any_font: bool) -> list[Path]:
    "The pictures of the guide. @return: The files that were written to the folder `out`."
    with _demo(home, 'en', 1, any_font) as (app, workdir, first_use_with):
        camera = GuideCamera(app, install_theme(app), out, workdir, all_dark=all_dark)
        first_use_with(camera).run()
    return camera.pictures


def make_pictures_of_pages(
    out: Path, home: Path, language: str, look: str, any_font: bool, states: Collection[str]
) -> list[Path]:
    """
    These states in one language, as <name of the state>/<size>-<theme>.png. The theme never changes on the way, because
    Qt needs one or two seconds for that.

    @param look: A theme or LARGE_FONT, which is only shown in the small window and the light theme, because there texts
        are cut first.
    """
    has_large_font = look == LARGE_FONT
    name_of_theme = 'light' if has_large_font else look
    colors = {'light': LIGHT, 'dark': DARK, 'contrast': high_contrast_colors(high_contrast_system())}[name_of_theme]
    with _demo(home, language, LARGE_FONT_FACTOR if has_large_font else 1, any_font) as (app, workdir, first_use_with):
        theme = install_theme(app)
        theme.use(colors)
        camera = PageCamera(
            app,
            theme,
            out,
            workdir,
            name_of_theme=name_of_theme,
            sizes={LARGE_FONT: PAGE_SIZES['small']} if has_large_font else PAGE_SIZES,
            name_of_dialogs=LARGE_FONT if has_large_font else SIZE_OF_DIALOGS,
            states=states,
        )
        if 'components' in states:
            camera.take(sample_of_components(), 'components')
        if any(state != 'components' for state in states):
            first_use_with(camera).run()
    return camera.pictures


@contextlib.contextmanager
def _demo(
    home: Path, language: str, font_factor: float, any_font: bool
) -> Iterator[tuple[QApplication, Path, Callable[[Camera], '_FirstUse']]]:
    "The program and an invented Moodle site, without a trace of the user of this computer."
    # On Windows and macOS, no environment variable moves these settings away from the profile of the user.
    gui_settings.QSettings = lambda *_: QSettings(str(home / 'qt-settings.ini'), QSettings.Format.IniFormat)
    app = QApplication(['moodle-dl'])
    if FONT in QFontDatabase.families():
        app.setFont(QFont(FONT, round(FONT_SIZE * font_factor)))
    elif not any_font:
        raise SystemExit(f'Install the font {FONT}. With another font, all pictures would change.')
    install_translators(app, language)

    workdir = home / 'Moodle'
    workdir.mkdir()
    windows = []
    # The pictures shall not depend on the programs of this computer.
    for module in (ffmpeg_hint, download_page):
        module.is_ffmpeg_missing = lambda _options: False
    # As in the package for Windows. No real website is asked, because the time stands still.
    gui_updates.is_packaged = lambda: True
    gui_updates.installed_version_for_videos = lambda: INSTALLED_VERSION_FOR_VIDEOS
    gui_updates._now = lambda: DAY_OF_THE_LAST_LOOK
    updates_section.sys = types.SimpleNamespace(platform='win32')
    with demo_site.running_demo_site(language) as site:

        def first_use_with(camera: Camera) -> _FirstUse:
            opts = make_opts(workdir)
            window = MainWindow(opts)
            windows.append(window)
            window.resize(*WINDOW_SIZE)
            window.show()
            return _FirstUse(camera, site, window, opts)

        try:
            # Moodle-DL prints the changes of each run.
            with contextlib.redirect_stdout(io.StringIO()):
                yield app, workdir, first_use_with
        finally:
            site.go_on()
            for window in windows:
                window.close()
            AsyncWorker.wait_for_running(SECONDS_FOR_A_STEP)
            # Otherwise Qt writes them when the process ends, and makes the removed folder again.
            gui_settings.QSettings().sync()


class _FirstUse:
    """
    The steps build on each other, so their order matters. A state that only the pictures of the pages show is left
    out if the camera does not want it, so that the pictures of the guide do not depend on it.
    """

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
        self.look_at_states_without_files()
        self.ask_for_a_full_scan()
        self.look_at_missing_and_outdated_files()
        self.look_at_the_settings()
        self.cancel_a_download()
        self.turn_a_notification_on()
        self.camera.take_dialog(self.window.act_logout.trigger, 'log-out')
        if self.camera.wants('focus-dialog'):
            self.camera.take_dialog(self.window.act_logout.trigger, 'focus-dialog', has_focus=True)
        self.fail_to_log_out()
        self._look_at_the_login_after_a_damaged_file()
        self.fail_to_delete_old_cookies()
        self.look_at_unreadable_settings()
        self.start_with_a_double_click()

    def log_in(self) -> None:
        self.look_at_the_check_of_the_address()
        self.look_at_the_ways_to_log_in()
        self.look_at_the_logins_in_a_browser()
        self.look_at_a_new_login()
        self.show_ways()
        step = self.window.login_page.ways_step
        step.username_input.setText(self.site.username)
        if self.camera.wants('login-failed'):
            step.password_input.setText('wrong')
            step.show_failed_password(LoginFailureKind.WRONG_PASSWORD, ValueError())
            self.camera.take(self.window, 'login-failed')
            step.clear_messages()
        step.password_input.setText(self.site.password)
        self.camera.take(self.window, 'login')
        self.enter_the_password_at_the_demo_site()
        if self.camera.wants('courses-failed'):
            self.see_courses_that_can_not_be_loaded()
        else:
            self.window.login_page.ways_step.login_btn.click()

    def show_ways(self, is_at_another_address: bool = False, **settings) -> None:
        "@param settings: Fields of the SiteCheck"
        site_check = SiteCheck(parse_address(SHOWN_ADDRESS), SHOWN_ADDRESS, 'Nordhaven University')
        found = FoundMoodle(dataclasses.replace(site_check, **settings), is_at_another_address)
        self.window.login_page._show_ways(found)

    def enter_the_password_at_the_demo_site(self) -> None:
        page = self.window.login_page
        page.ways_step.other_address_btn.click()
        page.address_step.url_input.setText(self.site.base_url)
        page.address_step.accept_http_btn.click()
        self.camera.wait_until(lambda: page.ways_step is not None, 'the ways to log in')
        page.ways_step.username_input.setText(self.site.username)
        page.ways_step.password_input.setText(self.site.password)

    def look_at_the_check_of_the_address(self) -> None:
        step = self.window.login_page.address_step
        self.camera.take(self.window, 'login-address')
        step.url_input.setText(SHOWN_ADDRESS)
        if self.camera.wants('login-checking'):
            step.show_checking(True)
            self.camera.take(self.window, 'login-checking')
            step.show_checking(False)
        for name, kind, details in (
            ('login-no-address', SiteCheckKind.NOT_AN_ADDRESS, ''),
            ('login-key-as-address', SiteCheckKind.KEY_TO_AN_ACCOUNT, ''),
            ('login-not-reachable', SiteCheckKind.NOT_REACHABLE, 'Connection refused'),
            ('login-certificate', SiteCheckKind.CERTIFICATE, ''),
            ('login-no-moodle', SiteCheckKind.NO_MOODLE, ''),
            ('login-apps-off', SiteCheckKind.APPS_OFF, ''),
            ('login-maintenance', SiteCheckKind.MAINTENANCE, ''),
            ('login-server-problem', SiteCheckKind.SERVER_PROBLEM, 'HTTP status 503'),
            ('login-only-http', SiteCheckKind.ONLY_HTTP, ''),
        ):
            if self.camera.wants(name):
                step.show_failure(SiteCheckError(kind, details))
                self.camera.take(self.window, name)
        step.show_address(SHOWN_ADDRESS)

    def look_at_the_ways_to_log_in(self) -> None:
        page = self.window.login_page
        providers = IdentityProvider('Microsoft', 1), IdentityProvider('Nordhaven Account', 2)
        for name, settings in (
            ('login-page', {'type_of_login': TypeOfLogin.BROWSER}),
            ('login-provider', {'providers': providers[:1], 'shows_password_form': False}),
            ('login-providers', {'providers': providers, 'shows_password_form': False}),
            ('login-providers-and-form', {'providers': providers}),
            ('login-page-and-form', {'has_login_of_the_university': True}),
            ('login-unknown-ways', {'are_ways_known': False}),
            ('login-other-address', {'is_at_another_address': True}),
        ):
            if self.camera.wants(name):
                self.show_ways(**settings)
                self.camera.take(self.window, name)
        if self.camera.wants('login-other-ways'):
            self.show_ways()
            page.ways_step.others_btn.click()
            others = page.ways_step.form.verticalScrollBar()
            self.camera.take(self.window, 'login-other-ways', lambda: others.setValue(others.maximum()))
            page.ways_step.button_of(LoginWay.TOKEN).click()
            self.camera.take(self.window, 'login-token')
            page.token_login.back_btn.click()

    def look_at_a_new_login(self) -> None:
        page = self.window.login_page
        if self.camera.wants('login-again'):
            page._begin_anew(is_login_again=True)
            page.saved_moodle_step = SavedMoodleStep(ExpiredLoginError(), 'moodle.nordhaven.example', is_encrypted=True)
            page._show_new_view(page.saved_moodle_step)
            self.camera.take(self.window, 'login-again-checking')
            self.show_ways()
            self.camera.take(self.window, 'login-again')
        shown_site = parse_address(SHOWN_ADDRESS)
        for name, reason, settings in (
            ('login-moved', MovedMoodleError(shown_site.domain), {'is_at_another_address': True}),
            (
                'login-again-unencrypted',
                UnencryptedMoodleError(SHOWN_ADDRESS),
                {'site': dataclasses.replace(shown_site, use_http=True)},
            ),
        ):
            if self.camera.wants(name):
                page._begin_anew(is_login_again=True)
                page._reason = reason
                self.show_ways(**settings)
                self.camera.take(self.window, name)
        if page.is_login_again:
            page._begin_anew(is_login_again=False)
        if self.camera.wants('login-another-account'):
            self.show_ways()
            login = CheckedLogin(parse_address(SHOWN_ADDRESS), '', None, 1, 1, True, 'Robin Example')
            self.camera.take_dialog(
                lambda: page._ask_about_another_account(login, print, print), 'login-another-account'
            )
        if self.camera.wants('login-moodle-moved'):
            self.show_ways()
            login = CheckedLogin(parse_address(SHOWN_ADDRESS), '', None, 1, 1, True, 'Robin Example')
            old_site = parse_address('https://moodle.old-uni.example/')
            self.camera.take_dialog(
                lambda: page._ask_about_former_moodle(login, old_site, True, print, print), 'login-moodle-moved'
            )

    def look_at_the_logins_in_a_browser(self) -> None:
        "Without web pages, which would not be drawn here."
        page = self.window.login_page
        login_in_built_in_browser.WebLoginView = FakeWebLoginView
        for name, signal in (
            ('login-built-in-browser', 'page_shown'),
            ('login-page-not-loaded', 'login_not_offered'),
            ('login-only-password', 'only_password_can_help'),
            ('login-page-unencrypted', 'unencrypted_page_refused'),
        ):
            if self.camera.wants(name):
                self._open_login_page(TypeOfLogin.APP, None)
                getattr(page.built_in_browser.web_view, signal).emit()
                self.camera.take(self.window, name)
                page.built_in_browser.back_btn.click()
        if self.camera.wants('login-normal-browser'):
            self.show_ways()
            page.ways_step.button_of(LoginWay.NORMAL_BROWSER).click()
            self.camera.take(self.window, 'login-normal-browser')
            page.normal_browser.back_btn.click()
        if self.camera.wants('login-instead-of-built-in-browser'):
            self._open_login_page(TypeOfLogin.BROWSER, BrowserFault.DOES_NOT_START)
            self.camera.take(self.window, 'login-instead-of-built-in-browser')
            page.normal_browser.link_input.setText(SHOWN_ADDRESS)
            page.normal_browser.show_refused_link(WebAnswerProblem.NO_ANSWER)
            self.camera.take(self.window, 'login-wrong-link')
            page.normal_browser.back_btn.click()

    def _open_login_page(self, type_of_login: TypeOfLogin, fault: BrowserFault | None) -> None:
        "@param fault: Of the built-in browser, which is not tried here"
        page = self.window.login_page
        self.show_ways(type_of_login=type_of_login)
        page._opener = page.ways_step.button_of(LoginWay.LOGIN_PAGE)
        page._on_built_in_browser_checked(start_web_login(page.ways_step.found.site_check), fault)

    def see_courses_that_can_not_be_loaded(self) -> None:
        page = self.window.config_page
        with self.site.refusing():
            self.window.login_page.ways_step.login_btn.click()
            self.camera.wait_until(page.fetch_again_btn.isVisible, 'the refused courses')
            self.camera.take(self.window, 'courses-failed')
        if self.camera.wants('courses-login-expired'):
            page._on_login_needed(ExpiredLoginError())
            self.camera.take(self.window, 'courses-login-expired')
            page._on_fetch_error('')
        with self.site.waiting():
            page.fetch_again_btn.click()
            self.camera.take(self.window, 'courses-loading')

    def choose_courses(self) -> None:
        page = self.window.config_page
        self.camera.wait_until(lambda: self._find('course_2305') is not None, 'the courses')
        if self.camera.wants('courses-none-ticked'):
            self._look_at_a_choice_without_a_course()
        for course_id in (2291, 2305):
            self._find(f'course_{course_id}').setChecked(False)
        self.camera.take(self.window, 'courses')
        if self.camera.wants('unsaved-courses'):
            self.camera.take_dialog(self.window.act_download.trigger, 'unsaved-courses')
        if self.camera.wants('courses-no-match'):
            page.course_filter_input.setText('xyz')
            self.camera.take(self.window, 'courses-no-match')
            page.course_filter_input.clear()

        self._look_at_public_courses()

        def leave_out_a_section(dialog: QDialog) -> None:
            dialog.load_sections_btn.click()
            self.camera.wait_until(lambda: dialog.findChild(QCheckBox, 'section_218404') is not None, 'the sections')
            dialog.findChild(QCheckBox, 'section_218404').setChecked(False)

        self.camera.take_dialog(self._find('course_options_2184').click, 'course-options', leave_out_a_section)
        if self.camera.wants('course-options-unreadable') or self.camera.wants('course-options-unreadable-chosen'):
            config = self.window.config
            before = config.get_property_or('options_of_courses', {})
            config.set_property('options_of_courses', {**before, '2184': [5]})
            self.camera.take_dialog(self._find('course_options_2184').click, 'course-options-unreadable')
            self.camera.take_dialog(
                self._find('course_options_2184').click,
                'course-options-unreadable-chosen',
                lambda dialog: dialog.findChild(QPushButton, 'leave_empty_excluded_sections').click(),
            )
            config.set_property('options_of_courses', before)

    def _look_at_public_courses(self) -> None:
        page = self.window.config_page
        # The last one has no problem, as usual, and is in sight in each size.
        names = {118: 'History of Mathematics', 131: 'Introduction to Law', 127: 'Introduction to Python'}
        problems = {118: ProblemOfAChosenCourse.NOT_SHOWN, 131: ProblemOfAChosenCourse.NO_ACCESS}
        for course_id, name in names.items():
            page.config.add_public_course(course_id, name)
        page._known_public_courses |= {
            id_: ChosenPublicCourse(id_, name, problems.get(id_)) for id_, name in names.items()
        }
        page._show_public_courses()

        def scroll_to_the_end() -> None:
            page.course_scroll.verticalScrollBar().setValue(page.course_scroll.verticalScrollBar().maximum())

        self.camera.take(self.window, 'public-courses', scroll_to_the_end)
        page._on_remove_public_course(127)
        self.camera.take(self.window, 'public-course-removed')
        for course_id in (118, 131):
            page._on_remove_public_course(course_id)
        page.on_show()
        if self.camera.wants('only-public-courses') or self.camera.wants('last-public-course-removed'):
            self._look_at_a_page_without_own_courses()

        states = [
            (127, 'Introduction to Python', 'Computer Science', CourseState.CAN_BE_ADDED),
            (118, 'Introduction to Mathematics for Students of Economics', 'Mathematics', CourseState.ADDED),
            (131, 'Introduction to Law', 'Law', CourseState.NO_ACCESS),
            (2184, 'Introduction to Linear Algebra', 'Mathematics', CourseState.OWN),
        ]
        question = CourseQuestion(words='introduction')
        found = SearchResult(question, tuple(FoundCourse(*state) for state in states), 143, frozenset())
        nothing = SearchResult(CourseQuestion('id', '4711'), (), 0, frozenset())

        def show_failed_check(dialog: QDialog) -> None:
            dialog._on_found(found)
            dialog._checks[127] = WorkerSlot(dialog)
            dialog._on_check_failed(found.courses[0], RuntimeError('The answer of the Moodle has no sections.'))

        for name, typed, show in (
            ('add-public-course', 'introduction', lambda dialog: dialog._on_found(found)),
            ('add-public-course-searching', 'introduction', lambda dialog: dialog._show_that_moodle_searches()),
            ('add-public-course-none', '4711', lambda dialog: dialog._on_found(nothing)),
            (
                'add-public-course-other-server',
                'https://other.example/course/view.php?id=3',
                lambda dialog: dialog._on_search(),
            ),
            (
                'add-public-course-login-expired',
                'introduction',
                lambda dialog: dialog._show_error(ExpiredLoginError()),
            ),
            ('add-public-course-failed', 'introduction', show_failed_check),
        ):

            def prepare(dialog: QDialog, typed: str = typed, show: Callable[[QDialog], None] = show) -> None:
                dialog.course_input.setText(typed)
                show(dialog)

            self.camera.take_dialog(page.add_public_course_btn.click, name, prepare)

    def _look_at_a_page_without_own_courses(self) -> None:
        page = self.window.config_page
        own_courses = [{'id': id_, 'fullname': row.checkbox.text()} for id_, row in page._course_rows.items()]
        page.config.add_public_course(127, 'Introduction to Python')
        page._on_courses_fetched([], ChosenPublicCourses((ChosenPublicCourse(127, 'Introduction to Python'),)))
        self.camera.take(self.window, 'only-public-courses')
        page._on_remove_public_course(127)
        self.camera.take(self.window, 'last-public-course-removed')
        page._on_courses_fetched(own_courses, ChosenPublicCourses())
        page.on_show()

    def _look_at_a_choice_without_a_course(self) -> None:
        page, config = self.window.config_page, self.window.config
        page.radio_whitelist.setChecked(True)
        page.deselect_all_btn.click()
        page.save_btn.click()
        self.camera.take(self.window, 'courses-none-ticked')
        for name, course_ids in (('courses-none-listed', [2999]), ('courses-unreadable', 'Linear Algebra')):
            config.set_property('download_course_ids', course_ids)
            page.on_show()
            self.camera.take(self.window, name)
        config.remove_property('course_filter_mode')
        config.remove_property('download_course_ids')
        page.on_show()

    def _find(self, object_name: str) -> QWidget | None:
        return self.window.findChild(QWidget, object_name)

    def choose_what_to_download(self) -> None:
        page = self.window.config_page
        page.tabs.setCurrentWidget(page.options_tab)
        for option in (page.opt_descriptions, page.opt_linked_files, page.opt_calendars, page.opt_forums):
            option.setChecked(True)
        self.camera.take(self.window, 'what-to-download')
        section = page.opt_submissions.parentWidget()

        def scroll_to_the_section() -> None:
            top_of_section = section.mapTo(page.options_scroll.widget(), QPoint(0, 0)).y()
            page.options_scroll.verticalScrollBar().setValue(top_of_section)

        self.camera.take(self.window, 'seen-by-teachers', scroll_to_the_section)
        if self.camera.wants('ffmpeg-missing'):
            self.look_at_the_hint_about_ffmpeg()
        if self.camera.wants('explanation'):
            info = page.findChild(InfoButton, 'info_download_all_lesson_pages')
            info.click()
            self.camera.take(self.window, 'explanation', scroll_to_the_section)
            info.click()
        page.save_btn.click()
        self.camera.take(self.window, 'options-saved', lambda: page.options_scroll.verticalScrollBar().setValue(0))

    def look_at_the_hint_about_ffmpeg(self) -> None:
        page = self.window.config_page

        def scroll_to_the_hint() -> None:
            top_of_the_option = page.opt_linked_files.mapTo(page.options_scroll.widget(), QPoint(0, 0)).y()
            page.options_scroll.verticalScrollBar().setValue(top_of_the_option)

        with unittest.mock.patch.object(ffmpeg_hint, 'is_ffmpeg_missing', return_value=True):
            page._show_ffmpeg_hint(is_announced=False)
            self.camera.take(self.window, 'ffmpeg-missing', scroll_to_the_hint)
        with unittest.mock.patch.object(ffmpeg_hint, 'find_wrong_ffmpeg_location', return_value='/opt/ffmpeg/bin'):
            page._show_ffmpeg_hint(is_announced=False)
            self.camera.take(self.window, 'ffmpeg-wrong-place', scroll_to_the_hint)
        page._show_ffmpeg_hint(is_announced=False)

    def _wait_for_found_files(self, number: int) -> None:
        model = self.page._preview_model
        self.camera.wait_until(
            lambda: self.page._phase == Phase.PREVIEW and model.rowCount() == number, f'{number} found files'
        )

    def _wait_for_the_end_of_the_run(self) -> None:
        self.camera.wait_until(self.page.scan_btn.isVisible, 'the end of the run')

    def _wait_until_no_scan_runs(self) -> None:
        "The files are shown a moment before the scan has ended, and a new scan would wait for that."
        self.camera.wait_until(lambda: not self.page._workers.is_running, 'the end of the scan')

    def _scan_again(self, expected_files: int) -> None:
        self._wait_until_no_scan_runs()
        self.page.scan_btn.click()
        self._wait_for_found_files(expected_files)

    def download_the_files_of_last_week(self) -> None:
        if self.camera.wants('scanning'):
            with self.site.waiting():
                self.window.act_download.trigger()
                self.camera.take(self.window, 'scanning')
        else:
            self.window.act_download.trigger()
        self._wait_for_found_files(len(demo_site.FILES_OF_LAST_WEEK))
        self.page.start_btn.click()
        self._wait_for_the_end_of_the_run()
        if self.camera.wants('downloaded'):
            self.camera.take(self.window, 'downloaded')
            with (
                unittest.mock.patch.object(download_page, 'is_ffmpeg_missing', return_value=True),
                unittest.mock.patch.object(self.page._task_model, 'has_videos_of_other_websites', return_value=True),
            ):
                self.page._on_notify_done()
                self.camera.take(self.window, 'downloaded-without-ffmpeg')
            self.page._on_notify_done()
            self._look_at_the_command_after_a_download()
            self._scan_again(0)
            self.camera.take(self.window, 'no-new-files')

    def _look_at_the_command_after_a_download(self) -> None:
        page, name = self.page, 'save-history.sh'
        page._phase = Phase.NOTIFYING
        page._command.start(name)
        page._command._show_as_running()
        self.camera.take(self.window, 'command-running')
        page._show_waiting_for_the_last_run()
        self.camera.take(self.window, 'waiting-for-the-command')
        page._show_list(True)
        failure = PostSyncCommandError(
            CommandFailureKind.EXIT_STATUS,
            name,
            128,
            "fatal: unable to auto-detect email address (got 'me@laptop.(none)')",
        )
        log_path = '/home/me/Nextcloud/Studium/Wintersemester/Moodle-DL/MoodleDL.log'
        with unittest.mock.patch.object(command_after_download, 'path_of_log_file', return_value=log_path):
            page._on_command_ended(CommandResult(name, failure))
        page._on_notify_done()
        self.camera.take(self.window, 'command-failed')
        page.command_message.clear()
        page._command.reset()

    def scan_and_skip_files(self) -> None:
        # Six new ones, two changed, one moved, and the old exam.
        number_of_files = 9
        self._scan_again(number_of_files)
        if self.camera.wants('all-skipped'):
            self.page._preview_model.tick_all()
            self.page.skip_bar.skip_btn.click()
            self.camera.take(self.window, 'all-skipped')
            self._scan_again(number_of_files)
        self._tick(demo_site.OLD_EXAM)
        self.page.skip_bar.always_skip_btn.click()
        self.camera.take(self.window, 'found-files')
        if self.camera.wants('command-announced'):
            self.window.config.set_property('post_sync_command', 'save-history.sh')
            self.page._show_preview()
            self.camera.take(self.window, 'command-announced')
            self.window.config.remove_property('post_sync_command')
            self.page._show_preview()
        self._tick(demo_site.RECORDING)
        self.camera.take(self.window, 'ticked-file')
        self.camera.take(self.window, 'focus-button', focused=self.page.start_btn)
        self.page.table_view.setCurrentIndex(self.page._preview_model.index(1, self.page._preview_model.COL_FILENAME))
        self.camera.take(self.window, 'focus-list', focused=self.page.table_view)
        self._look_at_failed_saves()
        self._look_at_options_that_are_off()
        self._tick(demo_site.RECORDING, is_ticked=False)

    def _look_at_failed_saves(self) -> None:
        if self.camera.wants('skip-not-saved'):
            with self._damaged_config():
                self.page.skip_bar.always_skip_btn.click()
            self.camera.take(self.window, 'skip-not-saved', focused=self.page.skip_bar.always_skip_btn)
        if self.camera.wants('skip-not-undone'):
            lock = FileLock(self._config_path.with_name('config.json.lock'))
            lock.try_acquire()
            with unittest.mock.patch.object(config_file, '_LONGEST_WAIT_SECONDS', 0.05):
                self.page._remove_always_skip_entries(self.page._preview_model.always_skipped_rows())
            lock.release()
            self.camera.take(self.window, 'skip-not-undone')
        self.page.skip_message.clear()

    @property
    def _config_path(self) -> Path:
        return Path(self.opts.path) / 'config.json'

    @contextlib.contextmanager
    def _damaged_config(self) -> Iterator[None]:
        before = self._config_path.read_bytes()
        self._config_path.write_text('{\n    "language": "en"\n    "token": "x"\n}', encoding='utf-8')
        yield
        self._config_path.write_bytes(before)

    @contextlib.contextmanager
    def _options_that_are_off(self, **note: list | dict) -> Iterator[None]:
        copy = self._config_path.with_name('config.json.broken')
        copy.write_text('{', encoding='utf-8')
        message = self.page.switched_off_message
        self.window.config.set_property(KEY_OF_THE_NOTE, {**note, 'copy': copy.name})
        self.camera.wait_until(lambda: not message.isHidden(), 'the options that are off')
        yield
        message.hide_btn.click()
        copy.unlink()

    def _look_at_options_that_are_off(self) -> None:
        if self.camera.wants('few-options-switched-off'):
            with self._options_that_are_off(options=['download_submissions']):
                self.camera.take(self.window, 'few-options-switched-off')
        if self.camera.wants('options-switched-off') or self.camera.wants('courses-switched-off'):
            courses = list(self.window.config_page._course_checkboxes)[:1]
            with self._options_that_are_off(
                options=[key for key in keys_of_permissions(CONFIG) if key not in (OPEN_ATTEMPTS, 'use_all_ciphers')],
                courses={OPEN_ATTEMPTS: courses},
                servers=['files.nordhaven.example', 'media.nordhaven.example:8080'],
            ):
                self.camera.take(self.window, 'options-switched-off')
                self.window.act_config.trigger()
                self.camera.take(self.window, 'courses-switched-off')
                self.window.act_download.trigger()

        if self.camera.wants('settings-switched-off') or self.camera.wants('notifications-switched-off'):
            with self._options_that_are_off(
                options=['download_submissions', 'skip_cert_verify'], servers=['files.nordhaven.example']
            ):
                self.window.act_settings.trigger()
                self.camera.take(self.window, 'settings-switched-off')
                self._leave_out_the_invented_folder(self.window)
                self.window.act_notifications.trigger()
                self.camera.take(self.window, 'notifications-switched-off')
                self.window.act_download.trigger()

    def _look_at_the_login_after_a_damaged_file(self) -> None:
        if not self.camera.wants('logged-out-with-copy'):
            return
        with self._options_that_are_off(options=['download_submissions']):
            self.window._set_logged_in(False)
            self.window.stack.setCurrentIndex(self.window.PAGE_LOGIN)
            address = self.window.login_page.address_step.url_input
            saved_address = address.text()
            address.setText(SHOWN_ADDRESS)
            self.window.login_page.show_logged_out()
            self.camera.take(self.window, 'logged-out-with-copy')
            address.setText(saved_address)
            self.window._set_logged_in(True)
            self.window._show_page(self.window.PAGE_DOWNLOAD)

    def _tick(self, file: demo_site.Material, is_ticked: bool = True) -> None:
        model = self.page.table_view.model()
        names = [model.index(row, model.COL_FILENAME).data() for row in range(model.rowCount())]
        tick = model.index(names.index(self.site.shown(file).filename), model.COL_SELECT)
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
        self.opts.command_line_options['max_parallel_downloads'] = 2
        self.page.start_btn.click()

        done = (demo_site.SOLUTIONS.changed(), demo_site.LECTURE_12, demo_site.EXERCISES, demo_site.EXAMPLES)
        loaded_bytes = sum(file.size_bytes for file in done) + bytes_of_recording + bytes_of_slides
        self.camera.wait_until(
            lambda: self.page.stats_label.text().startswith(size_text(loaded_bytes)), 'the files that stand still'
        )
        self.camera.take(self.window, 'downloading')
        if self.camera.wants('cancel-downloads'):
            self.camera.take_dialog(self.page.cancel_btn.click, 'cancel-downloads')

        self.camera.take_dialog(self.site.go_on, 'failed-files')
        self._wait_for_the_end_of_the_run()
        del self.opts.command_line_options['max_parallel_downloads']
        self.camera.take(self.window, 'failed-file')
        if self.camera.wants('update-offered'):
            self.look_at_the_offer_after_a_failed_video()
        if self.camera.wants('download-login-expired'):
            self.page._on_login_needed(ExpiredLoginError())
            self.page._on_notify_done()
            self.camera.take(self.window, 'download-login-expired')
            self.page.login_needed_message.clear()
            self.page._on_notify_done()
        if self.camera.wants('server-without-encryption'):
            self._look_at_a_server_without_encryption()

    def _look_at_a_server_without_encryption(self) -> None:
        server = 'files.uni.example'
        [task] = [task for task in self.page._task_model._tasks if task.status.state is TaskState.FAILED]
        refusal = UnencryptedFileError(server, is_led=False, server_to_allow=server)
        with unittest.mock.patch.object(task.status, 'error', refusal):
            self.page._on_notify_done()
            self.camera.take(self.window, 'server-without-encryption')
            self.camera.take_dialog(self.page.unencrypted_message.allow_btn.click, 'allow-unencrypted-server')
        self.page.unencrypted_message.clear()
        self.page._on_notify_done()

    def look_at_states_without_files(self) -> None:
        if not self.camera.wants('scan-failed'):
            return
        with self.site.refusing():
            self._wait_until_no_scan_runs()
            self.page.scan_btn.click()
            self._wait_for_the_end_of_the_run()
            self.camera.take(self.window, 'scan-failed')
            self.page._phase = Phase.SCANNING
            self.page._on_login_needed(ExpiredLoginError())
            self.camera.take(self.window, 'scan-login-expired')
            host = parse_address(SHOWN_ADDRESS).domain
            for name, reason in (
                ('scan-moved', MovedMoodleError(host)),
                ('scan-moved-for-now', MovedMoodleError(host, is_temporary=True)),
                ('scan-unencrypted', UnencryptedMoodleError(SHOWN_ADDRESS)),
                ('logged-out-elsewhere', LoggedOutError()),
            ):
                self.page.login_needed_message.show_before_a_scan(reason)
                self.camera.take(self.window, name)
            self.page.login_needed_message.clear()
        for name, error in (
            ('scan-needs-the-browser', RequestRejectedError('Change your password', 'forcepasswordchangenotice')),
            ('scan-without-database', DatabaseError('database disk image is malformed')),
        ):
            self.page._on_scan_failed(error)
            self.camera.take(self.window, name)
        self.page._show_waiting_for_the_last_run()
        self.camera.take(self.window, 'waiting-for-the-last-run')
        self.page._end_scan()
        self.camera.take(self.window, 'scan-stopped')
        with self._another_run():
            self._wait_until_no_scan_runs()
            self.page.scan_btn.click()
            self.camera.take(self.window, 'waiting-to-scan')
            # As if the drive knew no locks
            leftover = LeftoverFile(Path(self.opts.path) / 'running.lock', (0, 0))
            busy = RunLockedError(leftover.path, leftover)
            self.page._show_waiting(go_on_anyway.doubt_about_the_other_run(busy), can_go_on=True)
            self.camera.take(self.window, 'waiting-without-locks')
            with unittest.mock.patch.object(go_on_anyway, 'check_that_no_run_is_going_on', side_effect=busy):
                self.camera.take_dialog(self.page.go_on_btn.click, 'go-on-anyway')
            busy = RunLockedError(leftover.path, None, is_of_another_user=True)
            self.page._show_waiting(go_on_anyway.doubt_about_the_other_run(busy), can_go_on=False)
            self.camera.take(self.window, 'waiting-for-another-user')
        # The file that Moodle refuses, and the one that is always skipped
        self._wait_for_found_files(2)
        config = self.window.config
        config.set_property('course_filter_mode', 'whitelist')
        for course_ids, name in (([], 'no-chosen-course'), ([2999], 'chosen-course-not-listed')):
            config.set_property('download_course_ids', course_ids)
            self._scan_again(0)
            self.camera.take(self.window, name)
        config.set_property('download_course_ids', 'Linear Algebra')
        self._wait_until_no_scan_runs()
        self.page.scan_btn.click()
        self._wait_for_the_end_of_the_run()
        self.camera.take(self.window, 'scan-with-unreadable-choice')
        self._look_at_unreadable_settings()
        config.remove_property('download_course_ids')
        config.set_property('course_filter_mode', 'blacklist')
        with self.site.waiting():
            self._wait_until_no_scan_runs()
            self.camera.close_dialog(self.page.full_scan_btn.click, lambda dialog: dialog.scan_btn.click())
            self.camera.take(self.window, 'full-scan-running')
        self._wait_for_found_files(2)
        self._wait_until_no_scan_runs()
        self._look_at_left_out_courses()
        self._look_at_a_moved_folder()

    def _look_at_unreadable_settings(self) -> None:
        wrong = {
            'download_path': 5,
            'misc_files_path': 5,
            'restricted_filenames': 'perhaps',
            'exclude_file_extensions': [5.5],
            'max_file_size': 'big',
            'download_domains_whitelist': [5],
            'download_domains_blacklist': [5],
        }
        for keys, name in (
            (['max_file_size'], 'scan-with-unreadable-setting'),
            (['always_skip_files'], 'scan-with-unreadable-skip-list'),
        ):
            self.page._on_scan_failed(
                UnreadableSettingError(tuple(keys), tuple(WrongValue(key, CONFIG[key].kind.expected) for key in keys))
            )
            self.camera.take(self.window, name)
        pictures = ('settings-unreadable', 'settings-unreadable-filters', 'settings-unreadable-chosen')
        if any(map(self.camera.wants, pictures)):
            config = self.window.config
            before = config.get_properties(wrong)
            with config.in_one_write():
                for key, value in wrong.items():
                    config.set_property(key, value)
            self.window.act_settings.trigger()
            for key, name in (
                ('misc_files_path', 'settings-unreadable'),
                ('max_file_size', 'settings-unreadable-filters'),
            ):
                show = functools.partial(self.window.settings_page.show_setting, key)
                self.camera.take(self.window, name, scroll=show)
            self._find('leave_empty_exclude_file_extensions').click()
            self.camera.take(
                self.window,
                'settings-unreadable-chosen',
                scroll=functools.partial(self.window.settings_page.show_setting, 'exclude_file_extensions'),
            )
            with config.in_one_write():
                for key in wrong:
                    config.remove_property(key)
                for key, value in before.items():
                    config.set_property(key, value)
            self.window.settings_page.discard_changes()
            self.window.act_download.trigger()
            self._wait_until_no_scan_runs()

    def _look_at_left_out_courses(self) -> None:
        own = LeftOutCourse(2184, Reason.NO_CONTENT, True, 'Linear Algebra')
        gone = LeftOutCourse(118, Reason.NOT_SHOWN, name='History of Mathematics')
        closed = LeftOutCourse(127, Reason.NO_ACCESS, name='Introduction to Python')
        faulty = LeftOutCourse(2184, Reason.SERVER_FAILS, True, 'Linear Algebra')
        unreadable = LeftOutCourse(
            2184,
            Reason.UNREADABLE_OPTIONS,
            True,
            'Linear Algebra',
            unreadable_options=('overwrite_name_with', 'excluded_sections'),
        )
        for name, courses in (
            ('own-course-left-out', [own]),
            ('course-with-unreadable-options', [unreadable]),
            (
                'courses-with-unreadable-options',
                [unreadable, dataclasses.replace(unreadable, course_id=2, name='Logic')],
            ),
            ('course-with-a-lasting-fault', [faulty]),
            ('public-course-left-out', [gone]),
            ('courses-left-out', [own, gone, closed, LeftOutCourse(4711, Reason.NOT_SHOWN)]),
            ('public-courses-left-out', [own, whole_list_is_refused('')]),
            ('', []),
        ):
            self.page.left_out_courses_message.clear()
            self.page._left_out_courses = courses
            self.page._show_preview()
            if courses:
                self.camera.take(self.window, name)
        plan = self.page._plan
        for missed, name in (((faulty,), 'course-with-a-fault'), ((), '')):
            scanned_courses = dataclasses.replace(plan.scanned_courses, missed=missed)
            self.page._plan = dataclasses.replace(plan, scanned_courses=scanned_courses)
            self.page._show_preview()
            if missed:
                self.camera.take(self.window, name)

    def _look_at_a_moved_folder(self) -> None:
        for kind, name in ((MoveKind.TWO_PLACES, 'files-in-two-places'), (MoveKind.FEW_FILES, 'many-files-not-here')):
            move = Move(
                kind=kind,
                old_folder='/home/alex/Moodle-DL',
                new_folder='/media/alex/USB/Moodle-DL',
                found_files=3,
                listed_files=120,
                is_another_place=True,
                has_old_settings=False,
                misc_files_path=Path(self.opts.path),
                download_path=Path(self.opts.path),
                new_paths={},
                paths_of_missing_files={},
                new_folders={},
                saved_folders=(None, None),
            )
            self.camera.take_dialog(lambda move=move: ask_about_move(self.window, move), name)
        self.page._has_followed_folder = True
        self.page._show_preview()
        self.camera.take(self.window, 'folder-followed')
        self.page._has_followed_folder = False
        self.page._has_followed_moodle = True
        self.page._show_preview()
        self.camera.take(self.window, 'moodle-followed')
        self.page._has_followed_moodle = False
        plan = self.page._plan
        files = [file for course in self.page._preview_model.get_remaining_courses() for file in course.files]
        self.page._plan = dataclasses.replace(plan, files_to_move=tuple(files))
        for file in files:
            file.moved = True
        self.page._show_preview()
        self.camera.take(self.window, 'only-moved-files')
        for file in files:
            file.moved = False
        self.page._plan = plan
        self.page._show_preview()

    @contextlib.contextmanager
    def _another_run(self) -> Iterator[None]:
        "As if a second Moodle-DL worked in the folder"
        with run_lock(Session(self.opts, self.window.config)):
            yield

    def look_at_a_list_that_another_run_made_outdated(self, number_of_files: int) -> None:
        with self._another_run():
            self.page.start_btn.click()
            self.camera.take(self.window, 'waiting-to-download')
            self.page.stop_waiting_btn.click()
        self._wait_until_no_scan_runs()
        with transaction(StateRecorder(self.window.config, self.opts).db_file) as cursor:
            cursor.execute('UPDATE files SET time_stamp = time_stamp + 1')
        old_plan = self.page._plan
        self.page.start_btn.click()
        self.camera.wait_until(lambda: self.page._plan is not old_plan, 'the new list')
        self._wait_for_found_files(number_of_files)
        self.camera.take(self.window, 'list-replaced')
        self._wait_until_no_scan_runs()

    def ask_for_a_full_scan(self) -> None:
        def wait_for_the_count(dialog: FullScanDialog) -> None:
            self.camera.wait_until(lambda: dialog.clean_box.isEnabled() or dialog.note.text(), 'the number of pages')

        def tick(dialog: FullScanDialog) -> None:
            wait_for_the_count(dialog)
            dialog.clean_box.click()

        def clean(dialog: FullScanDialog) -> None:
            tick(dialog)
            dialog.clean_btn.click()
            self.camera.wait_until(lambda: '3' in dialog.message.text(), 'the progress')

        def improve_until_the_stop(_session, _improvement, stop, on_progress) -> ImprovementResult:
            on_progress(3, 14)
            stop.wait()
            return ImprovementResult(improved=4, changed=2, failed=1, left_over=9)

        self.camera.take_dialog(self.page.full_scan_btn.click, 'full-scan', wait_for_the_count)
        if not self.camera.wants('full-scan-without-forums'):
            return
        old_pages = unittest.mock.patch('moodle_dl.gui.workers.find_old_pages', return_value=OldPages(old=[''] * 14))
        changed_pages = unittest.mock.patch(
            'moodle_dl.gui.workers.find_old_pages', return_value=OldPages(changed=[''] * 2)
        )
        with changed_pages:
            self.camera.take_dialog(self.page.full_scan_btn.click, 'full-scan-changed-pages', wait_for_the_count)
        with old_pages:
            self.camera.take_dialog(self.page.full_scan_btn.click, 'full-scan-clean', tick)
            with unittest.mock.patch('moodle_dl.gui.workers.improve_old_pages', improve_until_the_stop):
                # The picture closes the dialog, which stops the cleaning.
                self.camera.take_dialog(self.page.full_scan_btn.click, 'full-scan-cleaning', clean)
            self.camera.take(self.window, 'pages-cleaned')
            self.page.pages_message.clear()
        for option in ('download_forums', 'download_calendars'):
            self.window.config.set_property(option, False)
        self.camera.take_dialog(self.page.full_scan_btn.click, 'full-scan-without-forums', wait_for_the_count)
        with old_pages:
            self.camera.take_dialog(self.page.full_scan_btn.click, 'full-scan-clean-only', tick)
        for option in ('download_forums', 'download_calendars'):
            self.window.config.set_property(option, True)

    def look_at_missing_and_outdated_files(self) -> None:
        def wait_for_the_list(dialog: QDialog) -> None:
            self.camera.wait_until(dialog.refresh_btn.isEnabled, 'the list of files')

        if self.camera.wants('no-missing-files'):
            self.camera.take_dialog(self.window.act_missing_files.trigger, 'no-missing-files', wait_for_the_list)
        for file in (demo_site.LECTURE_11, demo_site.SLIDES):
            for path in Path(self.opts.path).rglob(self.site.shown(file).filename):
                path.unlink()

        def tick_first_file(dialog: QDialog) -> None:
            self.camera.wait_until(lambda: dialog.tree.topLevelItemCount() > 0, 'the list of files')
            dialog.tree.topLevelItem(0).child(0).setCheckState(0, Qt.CheckState.Checked)

        for action, name, question in (
            (self.window.act_missing_files, 'missing-files', 'download-again'),
            (self.window.act_old_files, 'outdated-copies', 'delete-copies'),
        ):
            self.camera.take_dialog(action.trigger, name, tick_first_file)
            if self.camera.wants(question):
                self._look_at_question(action.trigger, tick_first_file, question)

    def _look_at_question(self, open_dialog, prepare: Callable[[QDialog], None], name: str) -> None:
        "A question that a button of a dialog asks."

        def ask(dialog: QDialog) -> None:
            prepare(dialog)
            self.camera.wait_until(dialog.action_btn.isEnabled, 'the button of the ticked files')
            self.camera.take_dialog(dialog.action_btn.click, name)

        self.camera.close_dialog(open_dialog, ask)

    def look_at_the_updates(self) -> None:
        "In the settings"
        updates = self.window.updates
        page = self.window.settings_page
        section = page.updates_section

        def take(name: str, window: MainWindow = self.window, shown_part: str = '') -> None:
            shown_page = window.settings_page

            def scroll_to_the_section() -> None:
                scroll_area = shown_page.findChild(QWidget, 'settings_scroll_area')
                top_of_the_section = shown_page.updates_section.mapTo(scroll_area.widget(), QPoint(0, 0)).y()
                scroll_area.verticalScrollBar().setValue(top_of_the_section)
                if shown_part:
                    scroll_area.ensureWidgetVisible(getattr(shown_page.updates_section, shown_part))

            window.updates.changed.emit()
            self.camera.take(window, name, scroll_to_the_section)

        take('updates-never-looked')
        updates._remember_program(None)
        updates._remember_videos(None)
        take('updates-nothing-newer')
        updates._remember_program(NewProgram(NEW_VERSION, 'Moodle-DL-Windows-Setup.exe'))
        updates._remember_videos(NEW_VERSION_FOR_VIDEOS)
        take('updates-new')
        updates.is_looking = True
        section._show_that_it_looks()
        take('updates-looking', shown_part='look_message')
        updates.is_looking = False
        updates.has_look_failed = True
        section._show_result_of_look()
        take('updates-look-failed', shown_part='look_message')
        updates.has_look_failed = False
        section._on_remind()
        take('updates-remind-me', shown_part='look_message')
        section.look_message.clear()
        updates._save('quiet_since', '')
        updates.step = Step.RUNNING
        take('updates-running', shown_part='videos_card')
        for name, problem in (
            ('updates-not-reached', UpdateProblem.NOT_REACHED),
            ('updates-not-saved', UpdateProblem.NOT_SAVED),
            ('updates-does-not-work', UpdateProblem.DOES_NOT_WORK),
        ):
            updates._on_failed(UpdateError(problem, '', NEW_VERSION_FOR_VIDEOS))
            take(name, shown_part='videos_card')
        updates.step = Step.INSTALLED
        take('updates-installed', shown_part='videos_card')
        self._forget_updates()
        with unittest.mock.patch.object(gui_updates, 'is_packaged', return_value=False):
            window_of_pip = MainWindow(self.opts)
        window_of_pip.resize(*WINDOW_SIZE)
        window_of_pip.show()
        window_of_pip.updates._remember_program(NewProgram(NEW_VERSION, ''))
        window_of_pip.act_settings.trigger()
        take('updates-pip', window_of_pip)
        self._leave_out_the_invented_folder(window_of_pip)
        window_of_pip.close()
        self._forget_updates()

    def look_at_the_offer_after_a_failed_video(self) -> None:
        updates = self.window.updates
        with unittest.mock.patch.object(self.page._task_model, 'count_failed_videos', return_value=1):
            self.page._on_notify_done()
        for name, step in (
            ('update-offered', Step.NONE),
            ('update-running-download', Step.RUNNING),
            ('update-not-needed', Step.NOTHING_NEWER),
            ('update-installed-download', Step.INSTALLED),
        ):
            updates.step = step
            updates.changed.emit()
            self.camera.take(self.window, name)
        self._forget_updates()
        self.page.update_message.withdraw()

    def _forget_updates(self) -> None:
        updates = self.window.updates
        updates.step = Step.NONE
        updates._settings.remove('updates')
        updates.changed.emit()

    def look_at_the_settings(self) -> None:
        self.window.act_settings.trigger()
        self.camera.take(self.window, 'settings')
        page = self.window.settings_page
        if self.camera.wants('settings-not-saved'):
            with self._damaged_config():
                page.save()
            self.camera.take(self.window, 'settings-not-saved')
            page.save_bar.message.clear()
        if not self.camera.wants('settings-end'):
            self._leave_out_the_invented_folder(self.window)
            return
        scroll_bar = page.findChild(QWidget, 'settings_scroll_area').verticalScrollBar()
        page.exclude_extensions_input.setText('exe, msi, iso')
        page.domain_blacklist_input.setPlainText('ads.example.com')
        self.camera.take(self.window, 'settings-middle', lambda: scroll_bar.setValue(scroll_bar.maximum() // 2))
        self.look_at_the_updates()
        # The camera shows an invented folder there, which must not be saved.
        page.download_path_input.setText(self.window.config.get_download_path())
        page.misc_path_input.setText(self.window.config.get_misc_files_path())
        page.save_btn.click()
        self.camera.take(self.window, 'settings-end', lambda: scroll_bar.setValue(scroll_bar.maximum()))
        for name, entry in (('settings-command', 'save-history.sh'), ('settings-wrong-command', 'sh "')):
            self.window.config.set_property('post_sync_command', entry)
            page.command_settings.show_command(self.window.config)
            self.camera.take(self.window, name, lambda: scroll_bar.setValue(scroll_bar.maximum()))
        self.window.config.remove_property('post_sync_command')
        page.command_settings.show_command(self.window.config)
        page.unencrypted_servers_input.setPlainText('files.uni.example\nhttps://moodle.uni.example')
        page.save_btn.click()
        self.camera.take(
            self.window,
            'settings-wrong-server',
            lambda: scroll_bar.setValue(scroll_bar.maximum()),
            focused=page.unencrypted_servers_input,
        )
        scroll_bar.setValue(0)
        self._leave_out_the_invented_folder(self.window)
        self.opts.command_line_options['verbose'] = True
        self.window.act_settings.trigger()
        self.camera.take(self.window, 'settings-flags')
        del self.opts.command_line_options['verbose']
        self._leave_out_the_invented_folder(self.window)

    @staticmethod
    def _leave_out_the_invented_folder(window: MainWindow) -> None:
        "The camera has put it into the fields. The window would ask whether to save it."
        window.settings_page.discard_changes()

    def cancel_a_download(self) -> None:
        if not self.camera.wants('cancelled'):
            return
        self.site.show_files([*demo_site.FILES_OF_THIS_WEEK, demo_site.READING_LIST])
        self.site.hold(demo_site.READING_LIST, 20 * self.opts.download_chunk_size)
        # The saved settings lead to a scan. It also finds the refused file and the one that is always skipped.
        self.window.act_download.trigger()
        self._wait_for_found_files(3)
        self._wait_until_no_scan_runs()
        self.look_at_a_list_that_another_run_made_outdated(3)
        self.page.start_btn.click()
        self.camera.wait_until(lambda: self.page.progress_bar.value() > 0, 'the start of the download')
        self.camera.close_dialog(self.page.cancel_btn.click, is_accepted=True)
        self.camera.close_dialog(self.site.go_on)
        self._wait_for_the_end_of_the_run()
        self.camera.take(self.window, 'cancelled')

    def turn_a_notification_on(self) -> None:
        "Only after the last download, because each one would send a message."
        page = self.window.notifications_page
        self.window.act_notifications.trigger()
        page.ntfy.topic_input.setText('moodle-x7k2p9q4')
        page.ntfy.save_btn.click()
        page.telegram.token_input.setText('123456:invented')
        page.telegram.chat_id_input.setText('123456789')
        page.telegram.save_btn.click()
        page.on_show()
        self.camera.take(self.window, 'notifications')
        if not self.camera.wants('notifications-discord'):
            return
        page.telegram.pause_btn.click()
        self.camera.take(self.window, 'notifications-paused')
        self.camera.take_dialog(page.telegram.delete_btn.click, 'delete-channel')
        names = (
            'notifications-discord',
            'notifications-email',
            'notifications-ntfy',
            'notifications-xmpp',
            'notifications-length',
        )
        for number, name in enumerate(names, 1):
            page.tabs.setCurrentIndex(number)
            self.camera.take(self.window, name)
        page.tabs.setCurrentWidget(page.tabs.widget(2))
        page.mail.test_btn.click()
        self.camera.take(self.window, 'notifications-empty-fields')
        page.mail.sender_input.setText('robin@example.com')
        self.camera.take_dialog(lambda: page.channel_list.setCurrentRow(0), 'unsaved-channel')
        self.camera.take_dialog(self.window.close, 'unsaved-closing')
        page.discard_changes()

    def fail_to_log_out(self) -> None:
        if not self.camera.wants('log-out-failed'):
            return
        error = PermissionError(13, 'Permission denied', '/home/robin/Moodle/config.json')
        with (
            unittest.mock.patch('moodle_dl.gui.main_window.confirm', return_value=True),
            unittest.mock.patch('moodle_dl.gui.main_window.log_out', side_effect=error),
        ):
            self.camera.take_dialog(self.window.act_logout.trigger, 'log-out-failed')

    def fail_to_delete_old_cookies(self) -> None:
        if not self.camera.wants('login-old-cookies'):
            return
        page = self.window.login_page
        login = CheckedLogin(parse_address(SHOWN_ADDRESS), '', None, 1, 1, True)
        error = OldCookiesError(login, PermissionError(13, 'Permission denied', '/home/robin/Moodle/Cookies.txt'))
        self.camera.take_dialog(lambda: page._on_old_cookies_left(error, print, page.show), 'login-old-cookies')

    def look_at_unreadable_settings(self) -> None:
        if not self.camera.wants('unreadable-settings'):
            return
        folder = Path(self.opts.path) / 'broken'
        folder.mkdir()
        (folder / 'config.json').write_text('{"token": "x"\n "moodle_domain": 1}', encoding='utf-8')
        windows = []
        self.camera.take_dialog(lambda: windows.append(MainWindow(make_opts(folder))), 'unreadable-settings')
        windows[0].close()

    def start_with_a_double_click(self) -> None:
        "The same folder and its files, opened by the program of a package."
        if not self.camera.wants('folder-first-start'):
            return
        archive = Path(self.opts.path)
        home = archive.parent
        with self._double_click() as window:
            page = window._folder_page
            self.camera.take(window, 'folder-first-start')
            page.show_error(PermissionError(13, 'Permission denied', str(home / 'Moodle-DL')))
            self.camera.take(window, 'folder-refused')
            cloud = home / 'Nextcloud' / 'Uni'
            cloud.mkdir(parents=True)
            (cloud / 'thesis.odt').touch()
            page.choose(cloud)
            self.camera.take(window, 'folder-of-a-cloud')
            page.choose(archive)
            self.camera.take(window, 'folder-in-use')

        FolderMemory().remember(home / 'Moodle-DL', is_in_use=True)
        with self._double_click() as window:
            self.camera.take(window, 'folder-gone')
            with unittest.mock.patch.object(folder_page.QFileDialog, 'getExistingDirectory', return_value=str(cloud)):
                (cloud / 'thesis.odt').unlink()
                window._folder_page.other_btn.click()
            self.camera.take(window, 'folder-begin-anew')
        write_protected = unittest.mock.patch.object(
            desktop_window, 'look_at_last_folder', return_value=FolderState.WRITE_PROTECTED
        )
        with write_protected, self._double_click() as window:
            self.camera.take(window, 'folder-write-protected')

        FolderMemory().remember(cloud, is_in_use=False)
        long_folder = (
            home / 'Studium' / 'Einfuehrung_in_die_Programmierung_und_Softwaretechnik' / 'Wintersemester' / 'Moodle-DL'
        )
        long_folder.mkdir(parents=True)
        FolderMemory().remember(long_folder, is_in_use=False)
        FolderMemory().remember(archive, is_in_use=True)
        with self._double_click() as window:
            window.act_settings.trigger()
            self.camera.take(window, 'settings-of-a-double-click')
            self._leave_out_the_invented_folder(window)
            window.settings_page.switch_folder_btn.click()
            self.camera.take(window, 'switch-folder')
            window._folder_page.used_folder_btns[1].click()
            with unittest.mock.patch.object(type(window.download_page), 'is_downloading', True):
                self.camera.take_dialog(window._folder_page.continue_btn.click, 'switch-while-downloading')
            window._folder_page.show_open_elsewhere()
            self.camera.take(window, 'folder-open-elsewhere')
            window._folder_page.continue_btn.click()
            login = window.login_page.address_step.form.verticalScrollBar()
            self.camera.take(window, 'login-of-a-double-click', lambda: login.setValue(login.maximum()))
            self.camera.take_dialog(lambda: tell_that_no_window_answers(window), 'window-does-not-answer')

    @contextlib.contextmanager
    def _double_click(self) -> Iterator[DesktopWindow]:
        memory, place = FolderMemory(), WindowOfAFolder()
        last = memory.last()
        if place.take(Path(last.path) if last else None) is not Window.THIS_ONE:
            raise RuntimeError('Another window has this folder')
        window = DesktopWindow(dataclasses.replace(self.opts, path=None), memory, place)
        window.closing.connect(place.leave)
        window.show()
        try:
            yield window
        finally:
            window.close()
            # Otherwise the garbage collector deletes it at any time. The process crashes if Qt goes through all widgets
            # for a new style sheet at that moment.
            window.deleteLater()
            QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
