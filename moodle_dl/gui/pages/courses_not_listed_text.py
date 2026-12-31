from PySide6.QtCore import QCoreApplication


def describe_courses_not_listed(number: int) -> str:
    "@param number: Of the ticked courses that Moodle does not list. @return: Empty without such a course"
    if not number:
        return ''
    if number == 1:
        return QCoreApplication.translate(
            'CoursesNotListed',
            'Moodle does not list 1 ticked course at the moment. It is downloaded as soon as it is back.',
        )
    return QCoreApplication.translate(
        'CoursesNotListed',
        'Moodle does not list {} ticked courses at the moment. They are downloaded as soon as they are back.',
    ).format(number)
