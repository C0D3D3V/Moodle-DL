from collections.abc import Collection

from PySide6.QtCore import Signal

from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.widgets.long_lists import take_first_names
from moodle_dl.gui.widgets.message import Message
from moodle_dl.left_out_courses import LeftOutCourse, Reason


class LeftOutCoursesMessage(Message):
    "After a scan: the courses that Moodle did not give to it"

    # With the id of the course
    course_wanted = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName('left_out_courses_message')
        self.courses: list[LeftOutCourse] = []
        self.open_btn = button('open_left_out_course', self.tr('Open in Moodle'), 'globe')
        self.open_btn.clicked.connect(lambda: self.course_wanted.emit(self._named_courses()[0].course_id))
        self.add_button(self.open_btn)
        self.hide_btn = button('hide_left_out_courses', self.tr('Do not show again'), 'x')
        self.add_button(self.hide_btn)

    def show_courses(self, courses: Collection[LeftOutCourse], is_announced: bool) -> None:
        "@param courses: Nothing is shown without one."
        self.courses = list(courses)
        if not self.courses:
            self.clear()
            return
        named = self._named_courses()
        self.open_btn.setVisible(len(named) == 1 and named[0].is_own)
        self.show_text(self._describe(), 'warning', is_announced)

    def _named_courses(self) -> list[LeftOutCourse]:
        return [course for course in self.courses if course.reason is not Reason.LIST_REFUSED]

    def _describe(self) -> str:
        named = self._named_courses()
        own = [course for course in named if course.is_own]
        public = [course for course in named if not course.is_own]
        paragraphs = []
        if own and public:
            paragraphs.append(self._describe_own_and_public_courses([*own, *public]))
        elif own:
            paragraphs.append(self._describe_own_courses(own))
        elif public:
            paragraphs.append(self._describe_public_courses(public))
        if len(named) < len(self.courses):
            paragraphs.append(
                self.tr(
                    'Moodle does not answer the question about public courses, so they are left out. Your files stay,'
                    ' and each scan tries it again.'
                )
            )
        return '\n\n'.join(paragraphs)

    def _describe_own_courses(self, courses: list[LeftOutCourse]) -> str:
        if len(courses) == 1:
            return self.tr(
                'Moodle does not give the content of your course "{name}". Your files stay, and each scan tries it'
                ' again. If it stays like that, open the course in your browser and tell the support of your'
                ' university.'
            ).format(name=self._name_of(courses[0]))
        return self.tr(
            'Moodle does not give the content of {n} of your courses: {names}. Your files stay, and each scan tries it'
            ' again. If it stays like that, open the courses in your browser and tell the support of your university.'
        ).format(n=len(courses), names=self._names_of(courses))

    def _describe_own_and_public_courses(self, courses: list[LeftOutCourse]) -> str:
        return self.tr(
            '{n} courses are left out: {names}. Moodle does not show them, or does not give their content. Your files'
            ' stay, and each scan tries it again. If it stays like that, open the courses in your browser.'
        ).format(n=len(courses), names=self._names_of(courses, marks_public_ones=True))

    def _describe_public_courses(self, courses: list[LeftOutCourse]) -> str:
        if len(courses) > 1:
            return self.tr(
                '{n} public courses are left out: {names}. Moodle does not show them to you, or not their content. Your'
                ' files stay, and each scan tries it again.'
            ).format(n=len(courses), names=self._names_of(courses))
        [course] = courses
        if course.reason is Reason.NOT_SHOWN and not course.name:
            return self.tr(
                'Moodle does not show a public course with the number {id}. It is gone, or you may not see it. Your'
                ' files stay, and each scan looks for it again.'
            ).format(id=course.course_id)
        text = {
            Reason.NOT_SHOWN: self.tr(
                'Moodle does not show the public course "{name}". It is gone, or you may not see it. Your files stay,'
                ' and each scan looks for it again.'
            ),
            Reason.NO_ACCESS: self.tr(
                'Moodle does not let you see the content of the public course "{name}". Your files stay, and each scan'
                ' tries it again.'
            ),
            Reason.NO_CONTENT: self.tr(
                'Moodle does not give the content of the public course "{name}". Your files stay, and each scan tries'
                ' it again.'
            ),
        }[course.reason]
        return text.format(name=self._name_of(course))

    def _name_of(self, course: LeftOutCourse) -> str:
        return ' '.join(course.name.split()) or self.tr('course {id}').format(id=course.course_id)

    def _names_of(self, courses: list[LeftOutCourse], marks_public_ones: bool = False) -> str:
        names = [
            self.tr('{name} (public)').format(name=self._name_of(course))
            if marks_public_ones and not course.is_own
            else self._name_of(course)
            for course in courses
        ]
        named, more = take_first_names(names)
        text = ', '.join(named)
        return self.tr('{names} and {n} more').format(names=text, n=more) if more else text
