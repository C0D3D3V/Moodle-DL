from collections.abc import Sequence

from PySide6.QtCore import Signal

from moodle_dl.gui.widgets.forms import button
from moodle_dl.gui.widgets.long_lists import join_first_names
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.unreadable_settings_texts import names_of_options_of_a_course
from moodle_dl.left_out_courses import REASONS_IN_CONFIG, REASONS_OF_THE_WHOLE_LIST, LeftOutCourse, Reason


def _names_of_options(course: LeftOutCourse) -> str:
    return ', '.join(name for key, name in names_of_options_of_a_course().items() if key in course.unreadable_options)


class LeftOutCoursesMessage(Message):
    "After a scan: the courses that are left out although the user wants them"

    # With the id of the course
    course_wanted = Signal(int)
    # With the id of the first public course
    public_course_wanted = Signal(object)
    # With the id and the name of the course
    options_wanted = Signal(object, str)
    course_choice_wanted = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName('left_out_courses_message')
        self.courses: list[LeftOutCourse] = []
        self.options_btn = button('open_options_of_left_out_course', self.tr('Open options'), 'sliders-horizontal')
        self.options_btn.clicked.connect(self._on_open_options)
        self.add_button(self.options_btn)
        self.choose_btn = button('choose_left_out_courses', self.tr('Choose courses'), 'graduation-cap')
        self.choose_btn.clicked.connect(self.course_choice_wanted)
        self.add_button(self.choose_btn)
        self.open_btn = button('open_left_out_course', self.tr('Open in Moodle'), 'globe')
        self.open_btn.clicked.connect(lambda: self.course_wanted.emit(self._named_courses()[0].course_id))
        self.add_button(self.open_btn)
        self.show_public_btn = button('show_public_courses', self.tr('Show public courses'), 'graduation-cap')
        self.show_public_btn.clicked.connect(self._on_show_public_courses)
        self.add_button(self.show_public_btn)
        self.hide_btn = button('hide_left_out_courses', self.tr('Do not show again'), 'x')
        self.add_button(self.hide_btn)

    def show_courses(self, courses: Sequence[LeftOutCourse], is_announced: bool) -> None:
        "@param courses: Nothing is shown without one."
        self.courses = list(courses)
        if not self.courses:
            self.clear()
            return
        named = self._named_courses()
        self.open_btn.setVisible(len(named) == 1 and (named[0].is_own or named[0].reason is Reason.SERVER_FAILS))
        self.show_public_btn.setVisible(bool(self._removable_courses()) or self._has(Reason.LIST_UNREADABLE))
        number_of_unreadable = len(self._courses_with_unreadable_options())
        self.options_btn.setVisible(number_of_unreadable == 1)
        self.choose_btn.setVisible(number_of_unreadable > 1)
        self.show_text(self._describe(), 'warning', is_announced)

    def describe_missed_courses(self, courses: Sequence[LeftOutCourse]) -> str:
        "For the result of the scan: the server failed at them, which can pass by itself."
        if len(courses) == 1:
            return self.tr(
                'Your Moodle had a problem with the course "{name}", so this scan left it out. The next scan tries it'
                ' again.'
            ).format(name=self._name_of(courses[0]))
        return self.tr(
            'Your Moodle had a problem with these courses: {names}. This scan left them out, the next one tries them'
            ' again.'
        ).format(names=self._names_of(courses))

    def _on_open_options(self) -> None:
        [course] = self._courses_with_unreadable_options()
        self.options_wanted.emit(course.course_id, self._name_of(course))

    def _on_show_public_courses(self) -> None:
        if removable := self._removable_courses():
            self.public_course_wanted.emit(removable[0].course_id)
        else:
            self.course_choice_wanted.emit()

    def _has(self, reason: Reason) -> bool:
        return any(course.reason is reason for course in self.courses)

    def _courses_with_unreadable_options(self) -> list[LeftOutCourse]:
        return [course for course in self.courses if course.reason is Reason.UNREADABLE_OPTIONS]

    def _named_courses(self) -> list[LeftOutCourse]:
        "Those that Moodle did not give"
        others = (*REASONS_IN_CONFIG, *REASONS_OF_THE_WHOLE_LIST)
        return [course for course in self.courses if course.reason not in others]

    def _removable_courses(self) -> list[LeftOutCourse]:
        return [course for course in self._named_courses() if not course.is_own]

    def _describe(self) -> str:
        named = self._named_courses()
        own = [course for course in named if course.is_own]
        public = [course for course in named if not course.is_own]
        paragraphs = []
        if unreadable := self._courses_with_unreadable_options():
            paragraphs.append(self._describe_unreadable_options(unreadable))
        if self._has(Reason.LIST_UNREADABLE):
            paragraphs.append(
                self.tr(
                    'Moodle-DL can not read which public courses you have chosen, so they are left out. Your files'
                    ' stay. Add them again under Courses.'
                )
            )
        if named and all(course.reason is Reason.SERVER_FAILS for course in named):
            paragraphs.append(self._describe_courses_with_a_lasting_fault(named))
        elif own and public:
            paragraphs.append(self._describe_own_and_public_courses([*own, *public]))
        elif own:
            paragraphs.append(self._describe_own_courses(own))
        elif public:
            paragraphs.append(self._describe_public_courses(public))
        if self._has(Reason.LIST_REFUSED):
            paragraphs.append(
                self.tr(
                    'Moodle does not answer the question about public courses, so they are left out. Your files stay,'
                    ' and each scan tries it again.'
                )
            )
        return '\n\n'.join(paragraphs)

    def _describe_unreadable_options(self, courses: list[LeftOutCourse]) -> str:
        if len(courses) == 1:
            return self.tr(
                'The course "{name}" is left out, because Moodle-DL can not read these options of it: {options}.'
                ' Probably the file with your settings (config.json) was changed by hand. Your files stay. Open the'
                ' options, set them again and save.'
            ).format(name=self._name_of(courses[0]), options=_names_of_options(courses[0]))
        return self.tr(
            '{n} courses are left out, because Moodle-DL can not read some of their options: {names}. Probably the file'
            ' with your settings (config.json) was changed by hand. Your files stay. Open "Options" at each of them'
            ' under Courses, set them again and save.'
        ).format(
            n=len(courses),
            names=join_first_names([f'{self._name_of(course)} ({_names_of_options(course)})' for course in courses]),
        )

    def _describe_courses_with_a_lasting_fault(self, courses: list[LeftOutCourse]) -> str:
        if len(courses) > 1:
            return self.tr(
                'Moodle has had a problem with {n} courses for more than a day: {names}. Your files stay, and each scan'
                ' tries it again. Open the courses in your browser and tell the support of your university.'
            ).format(n=len(courses), names=self._names_of(courses))
        [course] = courses
        text = (
            self.tr(
                'Moodle has had a problem with your course "{name}" for more than a day. Your files stay, and each scan'
                ' tries it again. Open the course in your browser and tell the support of your university.'
            )
            if course.is_own
            else self.tr(
                'Moodle has had a problem with the public course "{name}" for more than a day. Your files stay, and'
                ' each scan tries it again. Open the course in your browser and tell the support of your university.'
            )
        )
        return text.format(name=self._name_of(course))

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

    def _names_of(self, courses: Sequence[LeftOutCourse], marks_public_ones: bool = False) -> str:
        names = [
            self.tr('{name} (public)').format(name=self._name_of(course))
            if marks_public_ones and not course.is_own
            else self._name_of(course)
            for course in courses
        ]
        return join_first_names(names)
