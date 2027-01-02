import logging

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QRadioButton,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from moodle_dl.config import ConfigHelper
from moodle_dl.config_schema import view_logging_option
from moodle_dl.core.errors import LoginNeededError
from moodle_dl.core.public_courses import ChosenPublicCourse, ChosenPublicCourses
from moodle_dl.gui.dialogs import run_dialog
from moodle_dl.gui.pages.chosen_courses_texts import describe_courses_not_listed
from moodle_dl.gui.theme import SPACE, SPACE_BESIDE_A_PAGE, SPACE_LARGE, SPACE_SMALL, WIDEST_FORM, set_kind
from moodle_dl.gui.unsaved_changes import describe_loss, values_of_controls
from moodle_dl.gui.widgets.adaptive import Columns, FlowRow
from moodle_dl.gui.widgets.course_row import CourseRow
from moodle_dl.gui.widgets.empty_state import EmptyState
from moodle_dl.gui.widgets.ffmpeg_hint import FfmpegHint
from moodle_dl.gui.widgets.forms import (
    ChoiceGroup,
    LabelWithInfo,
    SearchField,
    Section,
    add_sections,
    button,
    option,
    option_indent,
    text_label,
)
from moodle_dl.gui.widgets.info import close_explanations
from moodle_dl.gui.widgets.login_needed import LoginNeededMessage
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import PageScroll, bring_into_sight
from moodle_dl.gui.widgets.public_courses_list import PublicCoursesList
from moodle_dl.gui.widgets.row_keys import RowKeys
from moodle_dl.gui.widgets.save_bar import SAVE_KEY, SaveBar
from moodle_dl.gui.widgets.switched_off_message import SwitchedOffMessage
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import FetchCoursesWorker
from moodle_dl.shown_settings import ShownSettings

SEEN_BY_TEACHERS = 'seen by teachers'


def _option(config_key: str, name: str) -> QCheckBox:
    checkbox = QCheckBox(name)
    checkbox.setObjectName(config_key)
    return checkbox


class ConfigPage(QWidget):
    config_saved = Signal()

    def __init__(self, config: ConfigHelper, opts) -> None:
        super().__init__()
        self.config = config
        self.opts = opts
        self._workers = WorkerSlot(self)
        self._course_checkboxes: dict[int, QCheckBox] = {}
        self._course_rows: dict[int, CourseRow] = {}
        self._courses_loaded = False
        # Ids of courses that get the focus once the list is there
        self._public_course_to_show: int | None = None
        self._own_course_to_show: int | None = None
        # Also the removed ones, so that Undo knows their names and states
        self._known_public_courses: dict[int, ChosenPublicCourse] = {}
        self._last_answer = ChosenPublicCourses()
        # Text and level, while the courses load and after that failed. Holds back only the texts about the list, not
        # the list itself. Empty after an expired login, which has a message of its own.
        self._explanation_of_loading: tuple[str, str] | None = None
        # Its id and its place in config.json
        self._removed_course: tuple[int, int] | None = None
        # What the page showed when it was loaded or saved last
        self._saved_options: list = []
        self._shown_options = ShownSettings({}, {})
        self._saved_ticks: dict[int, bool] = {}
        self._is_blacklist_saved = False

        self._setup_ui()
        self._setup_shortcuts()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_BESIDE_A_PAGE, SPACE_LARGE, SPACE_BESIDE_A_PAGE, SPACE)
        layout.setSpacing(SPACE)
        header = QHBoxLayout()
        header.addWidget(text_label(self.tr('Courses'), 'title'), 1)
        self.fetch_btn = button('load_courses', self.tr('Load courses again'), 'refresh-cw')
        self.fetch_btn.clicked.connect(self._on_fetch_courses)
        header.addWidget(self.fetch_btn)
        layout.addLayout(header)
        self.login_needed_message = LoginNeededMessage()
        layout.addWidget(self.login_needed_message)
        self.switched_off_message = SwitchedOffMessage()
        layout.addWidget(self.switched_off_message)

        self.tabs = QTabWidget()
        self.tabs.tabBar().setObjectName('courses_or_options')
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.addTab(self._build_course_tab(), self.tr('Which courses'))
        self.options_tab = self._build_options_tab()
        self.tabs.addTab(self.options_tab, self.tr('What to download'))
        layout.addWidget(self.tabs, 1)

        self.save_bar = SaveBar('save_courses_and_options', self.tr('Save'))
        self.save_btn = self.save_bar.save_btn
        self.save_btn.clicked.connect(self._on_save)
        self.save_bar.clear_message_on_changes_in(self)
        layout.addWidget(self.save_bar)

    def _build_course_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE)
        layout.addWidget(self._build_course_views(), 1)
        # Below the list, so that no row moves away from the mouse, and also there if the list is empty now.
        self.removed_message = Message()
        self.undo_btn = button('undo_removal', self.tr('Undo'), 'undo-2')
        self.undo_btn.clicked.connect(self._on_undo_removal)
        self.removed_message.add_button(self.undo_btn)
        layout.addWidget(self.removed_message)
        self._below_the_list = self._build_what_stands_below_the_list()
        self._below_the_list.hide()
        layout.addWidget(self._below_the_list)
        return tab

    def _build_course_views(self) -> QWidget:
        self.no_courses = EmptyState(is_card=False)
        self.fetch_again_btn = button('load_courses_again', self.tr('Load courses again'), 'refresh-cw', 'primary')
        self.fetch_again_btn.clicked.connect(self._on_fetch_courses)
        self.no_courses.add_button(self.fetch_again_btn)
        self.add_first_public_course_btn = button(
            'add_first_public_course', self.tr('Add public course...'), 'circle-plus'
        )
        self.add_first_public_course_btn.clicked.connect(self._on_add_public_course)
        self.add_first_public_course_btn.hide()
        self.no_courses.add_button(self.add_first_public_course_btn)
        self.course_views = QStackedWidget()
        self.course_views.addWidget(self.no_courses)
        self.course_views.addWidget(self._build_course_list())
        return self.course_views

    def _build_course_list(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, SPACE, 0, 0)
        layout.setSpacing(SPACE)

        self.courses_status = Message()
        layout.addWidget(self.courses_status)

        self.course_filter_input = SearchField()
        self.course_filter_input.setObjectName('course_filter')
        self.course_filter_input.setPlaceholderText(self.tr('Find a course'))
        self.course_filter_input.setAccessibleName(self.tr('Find a course'))
        self.course_filter_input.setClearButtonEnabled(True)
        self.course_filter_input.textChanged.connect(self._on_filter_changed)
        tools = FlowRow(stretched=self.course_filter_input)
        self.select_all_btn = button('select_all_courses', self.tr('Tick all'))
        self.select_all_btn.clicked.connect(self._select_all_courses)
        self.select_all_btn.setEnabled(False)
        tools.add(self.select_all_btn)
        self.deselect_all_btn = button('select_no_course', self.tr('Tick none'))
        self.deselect_all_btn.clicked.connect(self._deselect_all_courses)
        self.deselect_all_btn.setEnabled(False)
        tools.add(self.deselect_all_btn)
        layout.addWidget(tools)

        self.no_match = text_label(self.tr('No course has these letters in its name.'), 'help')
        self.no_match.hide()
        layout.addWidget(self.no_match)
        self.course_scroll = PageScroll(margins=(1, 1, 1, 1))
        set_kind(self.course_scroll, 'card')
        self.course_scroll.setObjectName('course_list')
        self.course_scroll.setAccessibleName(self.tr('Courses'))
        self._row_keys = RowKeys(self, self.tr('The arrow keys lead to the other courses.'))
        self.course_list_layout = self.course_scroll.content
        self.course_list_layout.setSpacing(0)
        self.course_list_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.public_courses = PublicCoursesList()
        self.public_courses.options_requested.connect(self.open_options_of_course)
        self.public_courses.removal_requested.connect(self._on_remove_public_course)
        self.course_list_layout.addWidget(self.public_courses)
        layout.addWidget(self.course_scroll, 1)
        return tab

    def _build_what_stands_below_the_list(self) -> QWidget:
        "Only if there is a list"
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE)
        self.no_course_message = Message()
        layout.addWidget(self.no_course_message)
        self.add_public_course_btn = button('add_public_course', self.tr('Add public course...'), 'circle-plus')
        self.add_public_course_btn.clicked.connect(self._on_add_public_course)
        layout.addWidget(self.add_public_course_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.radio_whitelist = QRadioButton(self.tr('Leave it out until I tick it'))
        self.radio_blacklist = QRadioButton(self.tr('Download it too'))
        self.radio_whitelist.setObjectName('leave_out_new_courses')
        self.radio_blacklist.setObjectName('download_new_courses')
        self._mode_group = ChoiceGroup(self)
        self._mode_group.addButton(self.radio_whitelist)
        self._mode_group.addButton(self.radio_blacklist)
        self.radio_whitelist.setChecked(True)
        question = self.tr('When a new course appears in Moodle')
        layout.addWidget(text_label(question, 'label'))
        answers = FlowRow()
        for radio in (self.radio_whitelist, self.radio_blacklist):
            radio.setAccessibleDescription(question)
            radio.setEnabled(False)
            answers.add(radio)
        layout.addWidget(answers)
        self.radio_whitelist.toggled.connect(lambda: self._show_if_no_course_is_ticked(is_announced=False))
        return widget

    def _build_options_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, SPACE, 0, 0)

        self.opt_descriptions = _option('download_descriptions', self.tr('Descriptions'))
        self.opt_links_in_desc = _option('download_links_in_descriptions', self.tr('Links in descriptions'))
        self.opt_books = _option('download_books', self.tr('Books'))
        self.opt_ims_packages = _option('download_ims_packages', self.tr('Website packages'))
        self.opt_linked_files = _option('download_linked_files', self.tr('Linked files'))
        self.opt_cookie_files = _option('download_also_with_cookie', self.tr('Files that need a cookie'))
        self.opt_calendars = _option('download_calendars', self.tr('Calendars'))
        self.opt_forums = _option('download_forums', self.tr('Forums'))
        self.opt_quizzes = _option('download_quizzes', self.tr('Quizzes'))
        self.opt_open_attempts = _option('download_open_quiz_attempts', self.tr('Also open attempts'))
        self.opt_open_attempts.setEnabled(False)
        self.opt_quizzes.toggled.connect(self.opt_open_attempts.setEnabled)
        self.opt_databases = _option('download_databases', self.tr('Databases'))
        self.opt_workshops = _option('download_workshops', self.tr('Workshops'))
        material = [
            (
                self.opt_descriptions,
                self.tr('Texts of activities and sections as Markdown files, with their pictures and files.'),
            ),
            (
                self.opt_links_in_desc,
                self.tr('What the descriptions link to, and the pictures and files of Moodle inside.'),
            ),
            (self.opt_books, self.tr('Book pages as HTML.')),
            (
                self.opt_ims_packages,
                self.tr('Learning material that a teacher uploads as a small website (IMS content package).'),
            ),
            (
                self.opt_linked_files,
                self.tr('Files and videos on other websites that a course links to. Can be large.'),
            ),
            (self.opt_cookie_files, self.tr('Files that open only in a logged in browser.')),
            (self.opt_calendars, self.tr('Dates of the course calendar.')),
        ]
        activities = [
            (self.opt_forums, self.tr('Posts and attachments.')),
            (self.opt_quizzes, self.tr('Your attempts and results.')),
            (self.opt_databases, self.tr('Entries of database activities.')),
            (self.opt_workshops, self.tr('Submissions and assessments.')),
        ]

        self.ffmpeg_hint = FfmpegHint(self.config)
        self.ffmpeg_hint.forget_btn.clicked.connect(self._on_forget_ffmpeg_location)

        self.options_scroll = PageScroll()
        self.options_scroll.setObjectName('download_options')
        self.options_scroll.widget().setMaximumWidth(WIDEST_FORM)
        content = self.options_scroll.content
        content.addWidget(text_label(self.tr('This applies to all courses.'), 'help'))
        sections = [Section(self.tr('Course material')), Section(self.tr('Activities'))]
        for section, options in zip(sections, (material, activities), strict=True):
            layouts = {checkbox: option(checkbox, text) for checkbox, text in options}
            if self.opt_linked_files in layouts:
                layouts[self.opt_linked_files].addSpacing(SPACE_SMALL)
                layouts[self.opt_linked_files].addWidget(self.ffmpeg_hint)
            if self.opt_quizzes in layouts:
                layouts[self.opt_quizzes].addSpacing(SPACE_SMALL)
                layouts[self.opt_quizzes].addLayout(self._build_option_for_open_attempts())
            section.content.addWidget(Columns(list(layouts.values())))
        add_sections(content, *sections, self._build_view_logging_options())
        content.addStretch()
        layout.addWidget(self.options_scroll)
        for checkbox in self._options_with_videos():
            # Not toggled(): the page also sets the ticks when it opens, and then nothing is read out loud.
            checkbox.clicked.connect(self._show_ffmpeg_hint)
        return tab

    def _build_option_for_open_attempts(self) -> QVBoxLayout:
        open_attempts = option(
            self.opt_open_attempts,
            # The same words as OPEN_ATTEMPTS_WARNING
            self.tr(
                'Risk: if the time of an attempt is over, Moodle can hand it in because Moodle-DL reads it.'
                ' Moodle-DL avoids this, but can not rule it out.'
            ),
            more=self.tr(
                'Each scan then also reads the questions and your answers so far. Moodle-DL leaves out attempts with'
                ' less than ten minutes left, and all open attempts of a course that has an exam with the Safe Exam'
                ' Browser. But a teacher can change the time during a scan. An attempt that is handed in stays handed'
                ' in, and depending on the quiz, Moodle can also mark it as never handed in.'
            ),
        )
        open_attempts.setContentsMargins(option_indent(), 0, 0, 0)
        return open_attempts

    def _options_with_videos(self) -> list[QCheckBox]:
        return [self.opt_linked_files, *self.opt_view_logging_mods.values()]

    def _show_ffmpeg_hint(self, is_announced: bool) -> None:
        if any(checkbox.isChecked() for checkbox in self._options_with_videos()):
            self.ffmpeg_hint.show_problem(is_announced)
        else:
            self.ffmpeg_hint.clear()

    def _on_forget_ffmpeg_location(self) -> None:
        (self.ffmpeg_hint.forget_location() or self.opt_linked_files).setFocus()

    def _build_view_logging_options(self) -> Section:
        section = Section(
            self.tr('Teachers see a view, and the activity may count as completed'), 'eye', SEEN_BY_TEACHERS
        )
        self._add_view_after_change_options(section)
        section.content.addSpacing(SPACE)
        self._add_view_once_options(section)
        return section

    def _add_view_after_change_options(self, section: Section) -> None:
        section.content.addWidget(text_label(self.tr('Logged again only after the activity changed'), 'label'))
        self.opt_submissions = _option('download_submissions', self.tr('Submissions'))
        self.opt_lessons = _option('download_lessons', self.tr('Lessons'))
        self.opt_all_lesson_pages = _option('download_all_lesson_pages', self.tr('Also pages not reached yet'))
        self.opt_all_lesson_pages.setEnabled(False)
        self.opt_lessons.toggled.connect(self.opt_all_lesson_pages.setEnabled)
        all_pages = option(
            self.opt_all_lesson_pages,
            self.tr('Teachers also see views of pages you never opened. These pages can give away answers.'),
            more=self.tr(
                'Example: a lesson has 10 pages and you stopped at page 4. Without this option, pages 1 to 4 are saved,'
                ' and the others follow as you go on. With it, all 10 are saved, and teachers see views of pages 5 to'
                ' 10. Lessons you never started are not saved either way.'
            ),
        )
        all_pages.setContentsMargins(option_indent(), 0, 0, 0)
        section.content.addLayout(option(self.opt_submissions, self.tr('Your assignment submissions.')))
        section.content.addLayout(option(self.opt_lessons, self.tr('The lesson pages you have reached.')))
        section.content.addLayout(all_pages)

    def _add_view_once_options(self, section: Section) -> None:
        section.content.addLayout(
            LabelWithInfo(
                self.tr('The page is opened once per activity'),
                'label',
                'view_logging_videos',
                self.tr(
                    'Moodle offers these videos only through the page of the activity. Opening it is logged as if'
                    ' you had looked at the activity yourself.'
                ),
            )
        )
        self.opt_view_logging_mods = {
            'lti': QCheckBox(self.tr('Videos of external tools')),
            'kalvidres': QCheckBox(self.tr('Kaltura videos')),
            'helixmedia': QCheckBox(self.tr('Helix Media videos')),
        }
        for mod, checkbox in self.opt_view_logging_mods.items():
            checkbox.setObjectName(view_logging_option(mod))
            if mod == 'lti':
                section.content.addLayout(option(checkbox, self.tr('For example Opencast (LTI).')))
            else:
                section.content.addWidget(checkbox)

    def _setup_shortcuts(self) -> None:
        """Set up keyboard shortcuts."""
        save_shortcut = QShortcut(QKeySequence(SAVE_KEY), self)
        save_shortcut.activated.connect(self._on_save)

    def on_show(self) -> None:
        """Called when this page becomes visible."""
        self.save_bar.message.clear()
        self.removed_message.clear()
        close_explanations(self)
        self.discard_changes()
        if not self._courses_loaded:
            self._on_fetch_courses()

    def discard_changes(self) -> None:
        "Shows what is saved, without asking Moodle."
        self._load_current_options()
        self._note_shown_options()
        self._show_ffmpeg_hint(is_announced=False)
        if self._course_checkboxes:
            self._load_saved_courses(list(self._course_checkboxes))
            self._show_choice_of_courses(self._saved_ticks, self._is_blacklist_saved)
            self._show_number_of_chosen_courses()
            self._show_if_no_course_is_ticked(is_announced=False)
        shown_ids = [row.course_id for row in self.public_courses.rows]
        if self._courses_loaded and shown_ids != [course.course_id for course in self._choose_known_public_courses()]:
            self._show_public_courses()

    def show_options_changed_elsewhere(self) -> None:
        "What the user has changed here and not saved yet stays."
        on_the_page, shown = self._options(), self._shown_options
        if not shown.values:
            return
        focused = self.window().focusWidget()
        self._load_current_options()
        self._note_shown_options()
        for key in on_the_page:
            if shown.is_changed_by_the_user(key, on_the_page):
                self.options_tab.findChild(QCheckBox, key).setChecked(on_the_page[key])
        if focused is not None and focused.isEnabled():
            # An option below another one loses it while the other one is off for a moment.
            focused.setFocus()
        if any(box.isChecked() != on_the_page[box.objectName()] for box in self._options_with_videos()):
            # Otherwise the answer of "Forget this place" would go.
            self._show_ffmpeg_hint(is_announced=False)

    def _note_shown_options(self) -> None:
        self._saved_options = values_of_controls(self.options_tab)
        self._shown_options = self.config.note_what_a_page_shows(self._options())

    def show_course_choice(self) -> None:
        self.tabs.setCurrentIndex(0)
        self.tabs.tabBar().setFocus()

    def show_option(self, key: str) -> None:
        "@param key: Of config.json"
        self.tabs.setCurrentWidget(self.options_tab)
        checkbox = self.options_tab.findChild(QCheckBox, key)
        if checkbox is None or not checkbox.isEnabled():
            self.tabs.tabBar().setFocus()
            return
        checkbox.setFocus()
        self.options_scroll.follow(checkbox)

    def show_public_course(self, course_id: int) -> None:
        "Also if the courses still load"
        self.show_course_choice()
        self.course_filter_input.clear()
        self._public_course_to_show = None
        row = self.public_courses.row_of(course_id)
        if row is not None:
            row.remove_btn.setFocus()
            bring_into_sight(self.public_courses, row.remove_btn)
        elif self._workers.is_running:
            self._public_course_to_show = course_id

    def has_unsaved_changes(self) -> bool:
        return (
            values_of_controls(self.options_tab) != self._saved_options
            or bool(self._unsaved_ticks())
            or self._is_answer_unsaved()
        )

    def _options(self) -> dict[str, bool]:
        # The object name of an option is its key in config.json.
        return {checkbox.objectName(): checkbox.isChecked() for checkbox in self.options_tab.findChildren(QCheckBox)}

    def _unsaved_ticks(self) -> dict[int, bool]:
        return {
            course_id: checkbox.isChecked()
            for course_id, checkbox in self._course_checkboxes.items()
            if checkbox.isChecked() != self._saved_ticks[course_id]
        }

    def _is_answer_unsaved(self) -> bool:
        return bool(self._course_checkboxes) and self.radio_blacklist.isChecked() != self._is_blacklist_saved

    def describe_unsaved_changes(self, is_closing: bool) -> str:
        name = self.tr('Courses')
        leaves_out_a_course = not all(checkbox.isChecked() for checkbox in self._course_checkboxes.values())
        scans_all = (
            self.config.is_choice_of_courses_readable()
            and self.config.get_course_filter_mode() == 'blacklist'
            and not self.config.get_dont_download_course_ids()
        )
        if is_closing or not leaves_out_a_course or not scans_all:
            return describe_loss(name)
        return self.tr(
            'Not saved yet: {}. Without saving, your changes are lost, and Moodle-DL scans all your courses.'
        ).format(name)

    def _load_saved_courses(self, course_ids: list[int]) -> None:
        self._is_blacklist_saved = self.config.get_course_filter_mode() == 'blacklist'
        chosen_ids = self.config.find_chosen_courses(course_ids)
        self._saved_ticks = {course_id: course_id in chosen_ids for course_id in course_ids}

    def _show_choice_of_courses(self, ticks: dict[int, bool], is_blacklist: bool) -> None:
        "Without the signals of the boxes, which stand for a change by the user."
        (self.radio_blacklist if is_blacklist else self.radio_whitelist).setChecked(True)
        for course_id, checkbox in self._course_checkboxes.items():
            with QSignalBlocker(checkbox):
                checkbox.setChecked(ticks[course_id])

    def _load_current_options(self) -> None:
        """Load current config options into checkboxes."""
        try:
            self.opt_submissions.setChecked(self.config.get_download_submissions())
            self.opt_descriptions.setChecked(self.config.get_download_descriptions())
            self.opt_links_in_desc.setChecked(self.config.get_download_links_in_descriptions())
            self.opt_databases.setChecked(self.config.get_download_databases())
            self.opt_forums.setChecked(self.config.get_download_forums())
            self.opt_quizzes.setChecked(self.config.get_download_quizzes())
            self.opt_open_attempts.setChecked(self.config.get_download_open_quiz_attempts())
            self.opt_lessons.setChecked(self.config.get_download_lessons())
            self.opt_all_lesson_pages.setChecked(self.config.get_download_all_lesson_pages())
            self.opt_workshops.setChecked(self.config.get_download_workshops())
            self.opt_books.setChecked(self.config.get_download_books())
            self.opt_ims_packages.setChecked(self.config.get_download_ims_packages())
            self.opt_calendars.setChecked(self.config.get_download_calendars())
            self.opt_linked_files.setChecked(self.config.get_download_linked_files())
            self.opt_cookie_files.setChecked(self.config.get_download_also_with_cookie())
            opted_in_mods = self.config.get_view_logging_mods()
            for mod, checkbox in self.opt_view_logging_mods.items():
                checkbox.setChecked(mod in opted_in_mods)
        except (ValueError, ConfigHelper.NoConfigError):
            pass

    def _show_no_courses(self, icon: str, color_role: str, title: str, text: str, is_loading: bool = False) -> None:
        had_focus = self.fetch_again_btn.hasFocus()
        focused = self.window().focusWidget()
        was_focus_below = focused is not None and self._below_the_list.isAncestorOf(focused)
        self.course_views.setCurrentWidget(self.no_courses)
        self._below_the_list.hide()
        if was_focus_below and self.undo_btn.isVisible():
            self.undo_btn.setFocus()
        self.no_courses.show_reason(icon, color_role, title, text, is_loading)
        self.no_courses.announce_reason()
        is_error = color_role == 'error'
        self.fetch_again_btn.setVisible(is_error)
        self.add_first_public_course_btn.hide()
        # One of two equal buttons is enough.
        self.fetch_btn.setHidden(is_error)
        if had_focus and is_loading:
            self.tabs.tabBar().setFocus()

    def _show_course_choice(self) -> None:
        self.course_views.setCurrentIndex(1)
        self._below_the_list.show()
        self.fetch_btn.show()

    def _on_fetch_courses(self) -> None:
        """Fetch the course list from Moodle."""
        self.fetch_btn.setEnabled(False)
        self.login_needed_message.clear()
        self.setCursor(QCursor(Qt.CursorShape.BusyCursor))
        self._explanation_of_loading = self.tr('Your courses are loading...'), 'info'
        if self._is_list_shown():
            self.courses_status.show_text(*self._explanation_of_loading)
        else:
            self._show_no_courses('loader-circle', 'accent', self.tr('Your courses are loading...'), '', True)

        self._workers.start(
            FetchCoursesWorker(self.config, self.opts),
            {
                'courses_fetched': self._on_courses_fetched,
                'login_needed': self._on_login_needed,
                'error_occurred': self._on_fetch_error,
            },
        )

    def _is_list_shown(self) -> bool:
        return bool(self._course_rows or self.public_courses.rows)

    def _on_courses_fetched(self, courses: list, public_courses: ChosenPublicCourses) -> None:
        """Handle fetched course list."""
        self.fetch_btn.setEnabled(True)
        self.unsetCursor()
        self._courses_loaded = True
        self._last_answer = public_courses
        self._known_public_courses |= {course.course_id: course for course in public_courses.courses}
        unsaved_ticks, was_answer_unsaved = self._unsaved_ticks(), self._is_answer_unsaved()
        was_blacklist = self.radio_blacklist.isChecked()
        focused_name = self._find_name_of_focused_control_of_a_row()
        self._remove_courses()
        self.add_public_course_btn.show()
        self._can_choose_courses(bool(courses))

        # Add checkboxes for each course
        # Checked always means "this course will be downloaded"
        for course_info in courses:
            course_id = course_info['id']
            if course_id in self._course_rows:
                continue
            fullname = str(course_info['fullname'])
            row = CourseRow(course_id, fullname, self.tr('Options'))
            row.options_requested.connect(self.open_options_of_course)
            self.course_list_layout.insertWidget(self.course_list_layout.count() - 1, row)
            self._course_rows[course_id] = row
            self._course_checkboxes[course_id] = row.checkbox
        # The user can have added or removed one while the list was loading.
        self.public_courses.show_courses(self._choose_known_public_courses())
        self._explanation_of_loading = None
        self._explain_list()
        self._load_saved_courses(list(self._course_checkboxes))
        self._show_choice_of_courses(
            self._saved_ticks | unsaved_ticks, was_blacklist if was_answer_unsaved else self._is_blacklist_saved
        )
        for checkbox in self._course_checkboxes.values():
            checkbox.toggled.connect(self._on_course_toggled)

        self._lead_keys_through_the_rows()
        self._show_number_of_chosen_courses()
        self._show_if_no_course_is_ticked(is_announced=False)
        self._on_filter_changed(self.course_filter_input.text())
        for control in self._controls_of_rows():
            if control.objectName() == focused_name:
                control.setFocus()
        if self.tabs.tabBar().hasFocus():
            if self._public_course_to_show is not None:
                self.show_public_course(self._public_course_to_show)
            elif self._own_course_to_show in self._course_rows:
                self._show_own_course(self._own_course_to_show)
        self._public_course_to_show = self._own_course_to_show = None

    def _choose_known_public_courses(self) -> list[ChosenPublicCourse]:
        "@return: The chosen ones, as the settings have them now"
        return [
            self._known_public_courses.get(course_id)
            or ChosenPublicCourse(course_id, self.config.get_saved_name_of_course(course_id))
            for course_id in dict.fromkeys(self.config.get_download_public_course_ids())
        ]

    def _explain_list(self) -> None:
        if self._explanation_of_loading is not None:
            if self._is_list_shown() and self.course_views.currentWidget() is self.no_courses:
                self._show_course_choice()
                self.courses_status.show_text(*self._explanation_of_loading)
            return
        self.courses_status.clear()
        if not self._is_list_shown():
            self._show_no_courses(
                'graduation-cap',
                'accent',
                self.tr('Moodle lists no course for you'),
                self.tr('Courses appear here as soon as you are enrolled in them.'),
            )
            self.add_first_public_course_btn.show()
            return
        self._show_course_choice()
        texts, level = [], 'info'
        if not self._course_rows:
            texts.append(self.tr('Moodle lists no course in which you are enrolled.'))
        if self.public_courses.rows and self._last_answer.is_moodle_too_old:
            level = 'warning'
            texts.append(self.tr('Your Moodle is too old for public courses. They need Moodle 3.2 or newer.'))
        elif self.public_courses.rows and not self._last_answer.are_checked:
            level = 'warning'
            texts.append(
                self.tr('Moodle does not answer the question about public courses at the moment. They stay chosen.')
            )
        if not self.config.is_choice_of_public_courses_readable():
            level = 'warning'
            texts.append(self.tr('Moodle-DL can not read which public courses you have chosen. Add them again.'))
        if texts:
            self.courses_status.show_text('\n'.join(texts), level)

    def _rows_of_controls(self) -> list[list[QWidget]]:
        own_rows = [[row.checkbox, row.options_btn] for row in self._course_rows.values()]
        return [*own_rows, *self.public_courses.rows_of_controls()]

    def _controls_of_rows(self) -> list[QWidget]:
        return [control for row in self._rows_of_controls() for control in row]

    def _find_name_of_focused_control_of_a_row(self) -> str | None:
        focused = self.window().focusWidget()
        return focused.objectName() if focused in self._controls_of_rows() else None

    def _lead_keys_through_the_rows(self) -> None:
        self._row_keys.set_rows(self._rows_of_controls(), after=self.deselect_all_btn)

    def _on_add_public_course(self) -> None:
        from moodle_dl.gui.dialogs.add_public_course_dialog import AddPublicCourseDialog

        self.removed_message.clear()
        dialog = AddPublicCourseDialog(self.config, self.opts, self)
        run_dialog(dialog)
        if dialog.has_changed_the_choice:
            self._known_public_courses |= {
                course_id: ChosenPublicCourse(course_id, course.name) for course_id, course in dialog.added.items()
            }
            self._show_public_courses()
            self.config_saved.emit()
        if dialog.needed_login is not None:
            self.login_needed_message.new_login_wanted.emit(dialog.needed_login)
        elif dialog.own_course_to_show is not None:
            self._show_own_course(dialog.own_course_to_show)
        elif self._is_list_shown():
            self.add_public_course_btn.setFocus()

    def _show_own_course(self, course_id: int) -> None:
        self.course_filter_input.clear()
        row = self._course_rows.get(course_id)
        if row is None:
            # The user has enrolled since the list was loaded.
            self._own_course_to_show = course_id
            self.tabs.tabBar().setFocus()
            self._on_fetch_courses()
            return
        row.checkbox.setFocus()

    def _show_public_courses(self) -> None:
        "After a change of the choice. Ticks that are not saved stay."
        self.public_courses.show_courses(self._choose_known_public_courses())
        self._explain_list()
        self._lead_keys_through_the_rows()
        self._on_filter_changed(self.course_filter_input.text())
        self._show_if_no_course_is_ticked(is_announced=False)

    def _on_remove_public_course(self, course_id: int) -> None:
        name = self.public_courses.row_of(course_id).name
        shown = [row.course_id for row in self.public_courses.rows if not row.isHidden()]
        try:
            place = self.config.remove_public_course(course_id)
        except OSError as error:
            self.undo_btn.hide()
            self.removed_message.show_failed_save(error)
            bring_into_sight(self.removed_message)
            return
        self._removed_course = course_id, place
        self._show_public_courses()
        if course_id in self._course_rows:
            text = self.tr('"{name}" is removed from the public courses. Now the tick in the list above decides.')
        else:
            text = self.tr('"{name}" is removed and not downloaded any more. Your files stay.')
        self.undo_btn.show()
        self.removed_message.show_text(text.format(name=name), 'success')
        position = shown.index(course_id)
        neighbour = (shown[position + 1 :] or shown[:position][-1:] or [None])[0]
        row = self.public_courses.row_of(neighbour)
        if row is not None:
            row.remove_btn.setFocus()
            bring_into_sight(row, row.remove_btn)
        elif self.add_public_course_btn.isVisible():
            self.add_public_course_btn.setFocus()
        elif self.add_first_public_course_btn.isVisible():
            self.add_first_public_course_btn.setFocus()
        else:
            self.undo_btn.setFocus()
        bring_into_sight(self.removed_message, self.window().focusWidget())
        self.config_saved.emit()

    def _on_undo_removal(self) -> None:
        course_id, place = self._removed_course
        try:
            self.config.restore_public_course(course_id, place)
        except OSError as error:
            self.removed_message.show_failed_save(error)
            return
        self._show_public_courses()
        self.removed_message.clear()
        row = self.public_courses.row_of(course_id)
        if row.isHidden():
            self.course_filter_input.clear()
        row.remove_btn.setFocus()
        self.config_saved.emit()

    def _can_choose_courses(self, can_choose: bool) -> None:
        "Only a choice that can be saved: without loaded courses, saving keeps the old one."
        for control in (self.select_all_btn, self.deselect_all_btn, self.radio_whitelist, self.radio_blacklist):
            control.setEnabled(can_choose)

    def _on_course_toggled(self) -> None:
        self.save_bar.message.clear()
        self._show_number_of_chosen_courses()
        self._show_if_no_course_is_ticked(is_announced=self.no_course_message.isHidden())

    def _show_if_no_course_is_ticked(self, is_announced: bool) -> None:
        "Below the list, so that no row moves away from the mouse."
        _, ticked = self._current_choice()
        if ticked or not self._course_checkboxes:
            self.no_course_message.clear()
        else:
            self.no_course_message.show_text(self._explain_that_no_course_is_ticked(), 'warning', is_announced)

    def _explain_that_no_course_is_ticked(self) -> str:
        if self._keeps_unreadable_choice():
            return self.tr('Moodle-DL can not read which courses you have chosen. Tick them again, then save.')
        if self.public_courses.rows:
            return self.tr(
                'None of your own courses is ticked, so only the public courses are downloaded. Files that you already'
                ' have stay.'
            )
        text = self.tr('No course is ticked, so none of these courses is downloaded. Files that you already have stay.')
        if self.radio_blacklist.isChecked():
            return text
        not_listed = self.config.get_course_ids_not_offered(list(self._course_checkboxes), 'whitelist')
        return f'{text}\n{describe_courses_not_listed(len(not_listed))}'.strip()

    def _show_number_of_chosen_courses(self) -> None:
        if not self._course_checkboxes:
            self.tabs.setTabText(0, self.tr('Which courses'))
            return
        chosen = sum(cb.isChecked() for cb in self._course_checkboxes.values())
        self.tabs.setTabText(0, self.tr('Which courses ({} of {})').format(chosen, len(self._course_checkboxes)))

    def _on_fetch_error(self, error_msg: str) -> None:
        """Handle course fetch error."""
        self.fetch_btn.setEnabled(True)
        self.unsetCursor()
        title = self.tr('Your courses could not be loaded')
        advice = self.tr('Load them again, or log out and log in again.')
        self._explanation_of_loading = f'{title}. {advice}\n{error_msg}', 'error'
        if self._is_list_shown():
            self.courses_status.show_text(*self._explanation_of_loading)
        else:
            self._show_no_courses('circle-alert', 'error', title, f'{advice}\n{error_msg}')
        # Afterwards, because the focus can be on it.
        self.add_public_course_btn.hide()
        logging.error('Failed to fetch courses: %s', error_msg)

    def _on_login_needed(self, reason: LoginNeededError) -> None:
        self.fetch_btn.setEnabled(True)
        self.unsetCursor()
        self._explanation_of_loading = '', 'info'
        self.courses_status.clear()
        if not self._is_list_shown():
            self._show_no_courses('circle-alert', 'error', self.tr('Your courses could not be loaded'), '')
            # Only the new login is the next step.
            self.fetch_again_btn.hide()
            self.fetch_btn.show()
        self.add_public_course_btn.hide()
        self.login_needed_message.show_before_a_scan(reason)

    def _on_filter_changed(self, text: str) -> None:
        """Filter course checkboxes by search text."""
        needle = text.strip().lower()
        matches = 0
        for row in self._course_rows.values():
            is_match = needle in row.searchable_text
            row.setVisible(is_match)
            matches += is_match
        public_matches = self.public_courses.show_matches(needle)
        self._row_keys.shown_rows_changed()
        self.no_match.setVisible(self._is_list_shown() and not matches and not public_matches)
        self.select_all_btn.setEnabled(matches > 0)
        self.deselect_all_btn.setEnabled(matches > 0)

    def open_options_of_course(self, course_id: int, course_name: str) -> None:
        """Open per-course options dialog."""
        from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog

        if run_dialog(CourseOptionsDialog(self.config, self.opts, course_id, course_name, self)):
            self.config_saved.emit()

    def _select_all_courses(self) -> None:
        """Select all visible course checkboxes."""
        self._tick_shown_courses(True)

    def _deselect_all_courses(self) -> None:
        """Deselect all visible course checkboxes."""
        self._tick_shown_courses(False)

    def _tick_shown_courses(self, is_ticked: bool) -> None:
        for row in self._course_rows.values():
            if not row.isHidden():
                row.checkbox.setChecked(is_ticked)

    def forget_courses(self) -> None:
        "The next login can belong to somebody else."
        self._workers.drop()
        self._courses_loaded = False
        self.fetch_btn.setEnabled(True)
        self.unsetCursor()
        self._explanation_of_loading = None
        self.courses_status.clear()
        self.login_needed_message.clear()
        self._remove_courses()
        self._known_public_courses = {}
        self.removed_message.clear()
        self.course_filter_input.clear()
        self._can_choose_courses(False)
        self._show_number_of_chosen_courses()
        self._show_if_no_course_is_ticked(is_announced=False)

    def _remove_courses(self) -> None:
        for row in self._course_rows.values():
            self.course_list_layout.removeWidget(row)
            row.hide()
            row.deleteLater()
        self._course_rows.clear()
        self._course_checkboxes.clear()
        self.public_courses.show_courses([])
        self._saved_ticks = {}

    def _on_save(self) -> None:
        if not self.save():
            return
        if self._keeps_unreadable_choice():
            self.tabs.setCurrentIndex(0)
            self.save_bar.message.show_text(
                self.tr('Your options are saved, but not a choice of courses. Tick your courses again.'), 'warning'
            )
        else:
            self.save_bar.message.show_text(self.tr('Your choice is saved.'), 'success')

    def save(self) -> bool:
        """Save course selection and download options."""
        mode, _ = self._current_choice()
        try:
            with self.config.in_one_write():
                if self._course_checkboxes:
                    self.config.save_changed_choice_of_courses(
                        {course_id: cb.isChecked() for course_id, cb in self._course_checkboxes.items()},
                        self._saved_ticks,
                        mode,
                        'blacklist' if self._is_blacklist_saved else 'whitelist',
                    )
                self.config.save_settings_of_a_page(self._options(), self._shown_options)
        except OSError as error:
            self.save_bar.message.show_failed_save(error)
            return False
        self.removed_message.clear()
        # Another program can have changed what the user left alone.
        self.discard_changes()
        self.config_saved.emit()
        return True

    def _current_choice(self) -> tuple[str, list[int]]:
        "@return: The mode and the ticked courses"
        mode = 'blacklist' if self.radio_blacklist.isChecked() else 'whitelist'
        return mode, [course_id for course_id, cb in self._course_checkboxes.items() if cb.isChecked()]

    def _keeps_unreadable_choice(self) -> bool:
        "The ticks do not show an unreadable list, so only a choice that the user made here may replace it."
        has_new_choice = bool(self._unsaved_ticks()) or self._is_answer_unsaved()
        return not has_new_choice and not self.config.is_choice_of_courses_readable()
