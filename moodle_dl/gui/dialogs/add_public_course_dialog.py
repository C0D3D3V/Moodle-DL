import functools

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from moodle_dl.config import ConfigHelper
from moodle_dl.core.errors import LoggedOutError, LoginNeededError
from moodle_dl.core.public_courses import (
    COURSES_PER_PAGE,
    AddressOfAnotherServerError,
    CourseQuestion,
    CourseState,
    FoundCourse,
    NothingTypedError,
    OldMoodleError,
    SearchRefusedError,
    SearchResult,
    UnusableTextError,
    check_public_course,
    find_courses,
    find_more_courses,
    parse_question,
)
from moodle_dl.error_text import describe_error
from moodle_dl.failures import ExpiredLoginError, RunFailureKind, classify_failed_run
from moodle_dl.gui.accessibility import announce
from moodle_dl.gui.open_link import open_link
from moodle_dl.gui.pages.login_texts import explain_other_address
from moodle_dl.gui.theme import SPACE, SPACE_LARGE, set_kind
from moodle_dl.gui.widgets.adaptive import FlowRow
from moodle_dl.gui.widgets.empty_state import EmptyState
from moodle_dl.gui.widgets.forms import SearchField, button, set_button_look, text_label
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.page_scroll import PageScroll, bring_into_sight
from moodle_dl.gui.widgets.public_course_row import PublicCourseRow
from moodle_dl.gui.widgets.row_keys import RowKeys
from moodle_dl.gui.worker_slot import WorkerSlot
from moodle_dl.gui.workers import PublicCourseWorker

_LARGEST_SIZE = 780, 560


def _dialog_button(name: str, text: str, icon: str = '', kind: str = '') -> QPushButton:
    "Enter presses it when it has the focus. Without that, Enter would search again there."
    push_button = button(name, text, icon, kind)
    push_button.setAutoDefault(True)
    return push_button


class _FoundCourseRow(PublicCourseRow):
    def __init__(self, course: FoundCourse) -> None:
        course_id = course.course_id
        details = f'ID {course_id}, {course.category}' if course.category else f'ID {course_id}'
        super().__init__(course_id, course.name, details)
        self.course = course
        self.action_btn = _dialog_button(f'found_course_{course_id}', '')
        self.add_button(self.action_btn)


class AddPublicCourseDialog(QDialog):
    """Finds public courses and adds them. Each change is saved at once, so the window has only a button to close it."""

    def __init__(self, config: ConfigHelper, opts, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.opts = opts
        # What the page behind the window has to do after it was closed
        self.added: dict[int, FoundCourse] = {}
        self.has_changed_the_choice = False
        self.own_course_to_show: int | None = None
        self.needed_login: LoginNeededError | None = None

        self._login_of_the_message: LoginNeededError | None = None
        self._result: SearchResult | None = None
        self._rows: dict[int, _FoundCourseRow] = {}
        self._search = WorkerSlot(self)
        self._is_loading_more = False
        # By course id. A new search does not end them.
        self._checks: dict[int, WorkerSlot] = {}

        self.setWindowTitle(self.tr('Add a public course'))
        self.setMinimumSize(400, 360)
        letter = self.fontMetrics().averageCharWidth()
        self.resize(min(75 * letter, _LARGEST_SIZE[0]), _LARGEST_SIZE[1])
        self._setup_ui()
        # For Enter in the field. A button with the focus takes its place. Not earlier, because only a button that is in
        # the window already becomes the one of the window.
        self.search_btn.setDefault(True)
        self.course_input.setFocus()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_LARGE, SPACE_LARGE, SPACE_LARGE, SPACE_LARGE)
        layout.setSpacing(SPACE)
        scroll = PageScroll()
        layout.addWidget(scroll, 1)
        content = scroll.content
        content.addWidget(text_label(self.tr('Add a public course'), 'headline'))
        explanation = self.tr('A public course is one that you can open in Moodle without being enrolled.')
        content.addWidget(text_label(explanation, 'help'))

        label = text_label(self.tr('Name, address or number of the course'), 'label')
        content.addWidget(label)
        self.course_input = SearchField()
        self.course_input.setObjectName('public_course')
        self.course_input.setAccessibleName(label.text())
        self.course_input.setAccessibleDescription(explanation)
        self.course_input.setClearButtonEnabled(True)
        label.setBuddy(self.course_input)
        line = FlowRow(stretched=self.course_input)
        self.search_btn = _dialog_button('search_public_course', self.tr('Search'), '', 'primary')
        self.search_btn.clicked.connect(self._on_search)
        line.add(self.search_btn)
        content.addWidget(line)

        self.message = Message()
        self.login_btn = _dialog_button('log_in_again', self.tr('Log in again'), 'log-in', 'primary')
        self.login_btn.clicked.connect(self._on_log_in_again)
        self.message.add_button(self.login_btn)
        self.message.text_changed.connect(self._show_which_button_is_the_main_one)
        content.addWidget(self.message)
        self.number_of_results = text_label('', 'help')
        self.number_of_results.hide()
        content.addWidget(self.number_of_results)
        self.no_results = EmptyState()
        self.no_results.hide()
        content.addWidget(self.no_results, 1)
        self.results = QFrame()
        set_kind(self.results, 'card')
        self.results.hide()
        self._results_layout = QVBoxLayout(self.results)
        self._results_layout.setContentsMargins(1, 1, 1, 1)
        self._results_layout.setSpacing(0)
        content.addWidget(self.results)
        self._row_keys = RowKeys(self, self.tr('The arrow keys lead to the other courses.'))
        self.more_btn = _dialog_button('show_more_courses', '')
        self._show_whether_more_courses_load(False)
        self.more_btn.clicked.connect(self._on_show_more)
        self.more_btn.hide()
        content.addWidget(self.more_btn, 0, Qt.AlignmentFlag.AlignLeft)
        content.addStretch()

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.close_btn = _dialog_button('close', self.tr('Close'))
        self.close_btn.clicked.connect(self.reject)
        buttons.addWidget(self.close_btn)
        layout.addLayout(buttons)

    def done(self, result: int) -> None:
        # A check that still runs must not save anything after the window is closed.
        for slot in (self._search, *self._checks.values()):
            slot.shut_down()
        super().done(result)

    def _ask(self, slot: WorkerSlot, ask, on_done, on_failed) -> None:
        slot.start(
            PublicCourseWorker(self.config, self.opts, ask),
            {
                'done': on_done,
                'failed': on_failed,
                'error_occurred': lambda text: on_failed(RuntimeError(text)),
            },
        )

    def _on_search(self) -> None:
        self._search.drop()
        self._forget_results()
        try:
            question = parse_question(self.course_input.text(), self.config.get_moodle_URL())
        except UnusableTextError as error:
            self._show_error(error)
            self.course_input.setFocus()
            return
        self._show_that_moodle_searches()
        self._ask(self._search, lambda session: find_courses(session, question), self._on_found, self._on_search_failed)

    def _show_that_moodle_searches(self) -> None:
        title = self.tr('Moodle is searching...')
        self.no_results.show_reason('loader-circle', 'accent', title, '', is_working=True)
        self._show_in_place_of_results()

    def _show_in_place_of_results(self) -> None:
        self.no_results.show()
        self.no_results.announce_reason()
        bring_into_sight(self.no_results, self.window().focusWidget())

    def _forget_results(self) -> None:
        self.message.clear()
        self._show_whether_more_courses_load(False)
        self._result = None
        for row in self._rows.values():
            self._results_layout.removeWidget(row)
            row.hide()
            row.deleteLater()
        self._rows = {}
        self._row_keys.set_rows([], after=self.login_btn)
        for widget in (self.results, self.no_results, self.number_of_results, self.more_btn):
            widget.hide()

    def _on_search_failed(self, error: Exception) -> None:
        self.no_results.hide()
        self._show_error(error)

    def _on_found(self, result: SearchResult) -> None:
        self.no_results.hide()
        if result.courses:
            self._show_result(result)
            bring_into_sight(self._rows[result.courses[0].course_id], self.window().focusWidget())
            return
        self.no_results.show_reason('search', 'accent', *self._explain_empty_result(result.question))
        self._show_in_place_of_results()

    def _explain_empty_result(self, question: CourseQuestion) -> tuple[str, str]:
        if question.course_id is not None:
            return (
                self.tr('Moodle shows no course with the number {id}').format(id=question.course_id),
                self.tr('It does not exist, or you may not see it. Check the address, or search for the name.'),
            )
        return (
            self.tr('No course found'),
            self.tr(
                'Moodle finds words from the name, the short name and the description. Or paste the address of the'
                ' course from your browser.'
            ),
        )

    def _show_result(self, result: SearchResult) -> None:
        "Adds the rows of the courses that are not shown yet."
        self._result = result
        for course in result.courses:
            if course.course_id not in self._rows:
                self._add_row(course)
        self.results.show()
        self._row_keys.set_rows([[row.action_btn] for row in self._rows.values()], after=self.login_btn)
        self.more_btn.setVisible(result.has_more)
        if result.has_more:
            text = self.tr(
                'Moodle has found {n} courses. Here are the first {m}. More words make the list shorter.'
            ).format(n=result.total, m=len(result.courses))
        elif len(result.courses) == 1:
            text = self.tr('Moodle has found 1 course.')
        else:
            text = self.tr('Moodle has found {n} courses.').format(n=len(result.courses))
        self.number_of_results.setText(text)
        self.number_of_results.show()
        announce(self, text)

    def _add_row(self, course: FoundCourse) -> None:
        course_id = course.course_id
        row = self._rows[course_id] = _FoundCourseRow(course)
        row.action_btn.clicked.connect(functools.partial(self._on_action, course_id))
        self._results_layout.addWidget(row)
        self._show_state_of(course_id)

    def _show_state_of(self, course_id: int, is_new: bool = False) -> None:
        row = self._rows.get(course_id)
        if row is None:
            return
        add = self.tr('Add'), 'circle-plus'
        remove = self.tr('Remove'), 'x'
        if course_id in self._checks:
            state, action = ('loader-circle', 'accent', self.tr('Moodle is being asked...')), add
        elif row.course.state is CourseState.ADDED and is_new:
            state = 'circle-check', 'success', self.tr('Added, the next scan finds its files')
            action = remove
        else:
            state, action = {
                CourseState.CAN_BE_ADDED: (('circle-check', 'success', self.tr('You can see its content')), add),
                CourseState.ADDED: (('circle-check', 'success', self.tr('Already added')), remove),
                CourseState.NO_ACCESS: (
                    ('lock', 'muted', self.tr('No access without enrolling')),
                    (self.tr('Open in Moodle'), 'globe'),
                ),
                CourseState.OWN: (
                    ('graduation-cap', 'muted', self.tr('You are enrolled in it')),
                    (self.tr('Show in my list'), 'graduation-cap'),
                ),
                CourseState.UNKNOWN: (('', '', ''), add),
            }[row.course.state]
        row.show_state(*state)
        text, icon = action
        row.action_btn.setText(text)
        set_button_look(row.action_btn, icon, '')
        row.name_button(row.action_btn)
        self._row_keys.describe(row.action_btn, row.describe())

    def _on_action(self, course_id: int) -> None:
        if course_id in self._checks:
            return
        self.message.clear()
        course = self._rows[course_id].course
        if course.state is CourseState.OWN:
            self.own_course_to_show = course_id
            self.reject()
        elif course.state is CourseState.NO_ACCESS:
            self._open_in_moodle(course_id)
        elif course.state is CourseState.ADDED:
            self._remove(course)
        else:
            slot = self._checks[course_id] = WorkerSlot(self)
            self._show_state_of(course_id)
            self._ask(
                slot,
                lambda session: check_public_course(session, course),
                self._on_checked,
                lambda error: self._on_check_failed(course, error),
            )

    def _open_in_moodle(self, course_id: int) -> None:
        address = f'{self.config.get_moodle_URL().url_for_links}course/view.php?id={course_id}'
        if not open_link(address):
            self._show_message(self.tr('Your browser did not open. Open this address yourself: {}').format(address))

    def _on_checked(self, course: FoundCourse) -> None:
        del self._checks[course.course_id]
        if course.state is CourseState.NO_ACCESS:
            self._set_state(course, CourseState.NO_ACCESS)
            announce(self, f'{course.name}: {self.tr("No access without enrolling")}')
            return
        try:
            self.config.add_public_course(course.course_id, course.name)
        except OSError as error:
            self._set_state(course, course.state)
            self._show_failed_save(error)
            return
        self.has_changed_the_choice = True
        self.added[course.course_id] = course
        self._set_state(course, CourseState.ADDED)
        announce(self, self.tr('{name} is added.').format(name=course.name))

    def _on_check_failed(self, course: FoundCourse, error: Exception) -> None:
        del self._checks[course.course_id]
        # What the search said about its content is not certain any more.
        self._set_state(course, CourseState.UNKNOWN)
        self._show_error(error, course.name)

    def _remove(self, course: FoundCourse) -> None:
        try:
            self.config.remove_public_course(course.course_id)
        except OSError as error:
            self._show_failed_save(error)
            return
        self.has_changed_the_choice = True
        self.added.pop(course.course_id, None)
        self._set_state(course, CourseState.UNKNOWN)
        announce(self, self.tr('{name} is removed.').format(name=course.name))

    def _set_state(self, course: FoundCourse, state: CourseState) -> None:
        row = self._rows.get(course.course_id)
        if row is not None:
            row.course = FoundCourse(course.course_id, course.name, course.category, state)
            self._show_state_of(course.course_id, is_new=True)

    def _show_whether_more_courses_load(self, is_loading: bool) -> None:
        self._is_loading_more = is_loading
        more = self.tr('Show {n} more').format(n=COURSES_PER_PAGE)
        self.more_btn.setText(self.tr('Moodle is searching...') if is_loading else more)

    def _on_show_more(self) -> None:
        # It is not disabled, because that would take the focus from it.
        if self._is_loading_more:
            return
        result = self._result
        self._show_whether_more_courses_load(True)
        announce(self, self.more_btn.text())
        self._ask(
            self._search, lambda session: find_more_courses(session, result), self._on_more_found, self._on_more_failed
        )

    def _on_more_failed(self, error: Exception) -> None:
        self._show_whether_more_courses_load(False)
        self._show_error(error)

    def _on_more_found(self, result: SearchResult) -> None:
        self._show_whether_more_courses_load(False)
        self.message.clear()
        known_ids = set(self._rows)
        had_focus = self.more_btn.hasFocus()
        self._show_result(result)
        new_ids = [course.course_id for course in result.courses if course.course_id not in known_ids]
        if had_focus:
            (self._rows[new_ids[0]].action_btn if new_ids else self.course_input).setFocus()

    def _on_log_in_again(self) -> None:
        self.needed_login = self._login_of_the_message
        self.reject()

    def _show_failed_save(self, error: OSError) -> None:
        self.login_btn.hide()
        self.message.show_failed_save(error)
        bring_into_sight(self.message)

    def _show_error(self, error: Exception, name_of_course: str = '') -> None:
        "@param name_of_course: The one that could not be added. Its row can be out of sight, or gone."
        text = self._explain(error, name_of_course)
        self._show_message(text, error if isinstance(error, LoginNeededError) else None)

    def _show_message(self, text: str, needed_login: LoginNeededError | None = None) -> None:
        self._login_of_the_message = needed_login
        self.login_btn.setVisible(needed_login is not None)
        self.message.show_text(text, 'error')
        bring_into_sight(self.message)

    def _show_which_button_is_the_main_one(self, message: str) -> None:
        is_login_wanted = bool(message) and not self.login_btn.isHidden()
        set_button_look(self.search_btn, '', '' if is_login_wanted else 'primary')

    def _explain(self, error: Exception, name_of_course: str) -> str:
        if isinstance(error, NothingTypedError):
            return self.tr('Type a name, an address or a number.')
        if isinstance(error, AddressOfAnotherServerError):
            return self.tr(
                'This address leads to {host}, but you are logged in to {moodle}. Moodle-DL can only add courses from'
                ' there.'
            ).format(host=error.host, moodle=error.own_host)
        if isinstance(error, UnusableTextError):
            return self.tr(
                'This is not the address of a course. Open the course in your browser and copy its address. It has'
                ' course/view.php in it.'
            )
        if isinstance(error, SearchRefusedError):
            return self.tr(
                'Your Moodle does not let Moodle-DL search. Paste the address of the course from your browser, or type'
                ' its number.'
            )
        if isinstance(error, OldMoodleError):
            return self.tr('Your Moodle is too old for public courses. They need Moodle 3.2 or newer.')
        if isinstance(error, LoggedOutError):
            return self.tr('Moodle-DL was logged out somewhere else. Log in again, then add the course.')
        if isinstance(error, LoginNeededError) and not isinstance(error, ExpiredLoginError):
            return explain_other_address(error)
        if isinstance(error, LoginNeededError):
            return self.tr('Your login has expired. Log in again, then add the course.')
        if classify_failed_run(error) is RunFailureKind.CONNECTION:
            if not name_of_course:
                return self.tr(
                    'Moodle-DL could not reach your Moodle. Check your internet connection and search again.'
                )
            return self.tr(
                '"{name}" was not added. Moodle-DL could not reach your Moodle. Check your internet connection and'
                ' try again.'
            ).format(name=name_of_course)
        problem = self.tr('Your Moodle has a problem at the moment. Search again later.')
        if name_of_course:
            problem = self.tr(
                '"{name}" was not added. Your Moodle has a problem at the moment. Try again later.'
            ).format(name=name_of_course)
        return f'{problem}\n{describe_error(error)}'
