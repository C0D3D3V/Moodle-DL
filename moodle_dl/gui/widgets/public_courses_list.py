from PySide6.QtCore import Signal
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from moodle_dl.core.public_courses import ChosenPublicCourse, ProblemOfAChosenCourse
from moodle_dl.gui.theme import SPACE_MEDIUM, SPACE_SMALL
from moodle_dl.gui.widgets.forms import button, text_label
from moodle_dl.gui.widgets.public_course_row import PublicCourseRow


class _ChosenCourseRow(PublicCourseRow):
    def __init__(self, course_id: int, name: str) -> None:
        super().__init__(course_id, name, f'ID {course_id}')
        self.options_btn = button(f'course_options_{course_id}', self.tr('Options'), 'sliders-horizontal', 'flat')
        self.remove_btn = button(f'remove_public_course_{course_id}', self.tr('Remove'), 'x', 'flat')
        for control in (self.options_btn, self.remove_btn):
            self.add_button(control)


class PublicCoursesList(QWidget):
    "Below the own courses on the page Courses. Hidden without a public course."

    # With the id and the name of the course. The id is no int for Qt, because Moodle can send a larger number.
    options_requested = Signal(object, str)
    removal_requested = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[_ChosenCourseRow] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        heading = text_label(self.tr('Public courses'), 'heading')
        heading.setContentsMargins(SPACE_SMALL, SPACE_MEDIUM, SPACE_SMALL, 0)
        layout.addWidget(heading)
        explanation = text_label(
            self.tr('You can open them without being enrolled. Moodle-DL downloads all of them.'), 'help'
        )
        explanation.setContentsMargins(SPACE_SMALL, 0, SPACE_SMALL, SPACE_SMALL)
        layout.addWidget(explanation)
        self._rows_layout = QVBoxLayout()
        self._rows_layout.setSpacing(0)
        layout.addLayout(self._rows_layout)
        self.hide()

    def show_courses(self, courses: list[ChosenPublicCourse]) -> None:
        for row in self.rows:
            self._rows_layout.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.rows = [self._build_row(course) for course in courses]
        self.setVisible(bool(self.rows))

    def row_of(self, course_id: int) -> _ChosenCourseRow | None:
        return next((row for row in self.rows if row.course_id == course_id), None)

    def rows_of_controls(self) -> list[list[QPushButton]]:
        return [[row.options_btn, row.remove_btn] for row in self.rows]

    def show_matches(self, needle: str) -> int:
        "@return: How many rows are shown"
        matches = [needle in row.searchable_text for row in self.rows]
        for row, is_match in zip(self.rows, matches, strict=True):
            row.setVisible(is_match)
        self.setVisible(any(matches))
        return sum(matches)

    def _build_row(self, course: ChosenPublicCourse) -> _ChosenCourseRow:
        course_id = course.course_id
        name = course.name or self.tr('course {id}').format(id=course_id)
        row = _ChosenCourseRow(course_id, name)
        row.show_state(*self._describe_problem(course.problem))
        row.options_btn.clicked.connect(lambda: self.options_requested.emit(course_id, name))
        row.remove_btn.clicked.connect(lambda: self.removal_requested.emit(course_id))
        for control in (row.options_btn, row.remove_btn):
            row.name_button(control)
            description = self.tr('{details}, public course').format(details=row.details)
            control.setAccessibleDescription('. '.join(filter(None, (description, row.state_label.text().rstrip('.')))))
        self._rows_layout.addWidget(row)
        return row

    def _describe_problem(self, problem: ProblemOfAChosenCourse | None) -> tuple[str, str, str]:
        "@return: Icon, colour and text"
        if problem is ProblemOfAChosenCourse.NOT_SHOWN:
            text = self.tr('Moodle does not show it at the moment. It is gone, or you may not see it.')
            return 'triangle-alert', 'warning', text
        if problem is ProblemOfAChosenCourse.NO_ACCESS:
            return 'triangle-alert', 'warning', self.tr('Moodle does not let you see its content at the moment.')
        if problem is ProblemOfAChosenCourse.OWN:
            text = self.tr('You are enrolled in it by now. It also stands above, and it is downloaded only once.')
            return 'info', 'info', text
        return '', '', ''
