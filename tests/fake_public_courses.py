"""Courses of a FakeMoodle that can be found without being enrolled."""

from tests.fake_moodle import FakeMoodle, moodle_error

OWN_ID = 303
CATALOGUE = {
    103: ('Introduction to Python', 'Computer Science'),
    118: ('Introduction to Mathematics', 'Mathematics'),
    120: ('Introduction to Law', 'Law'),
    OWN_ID: ('Introduction to Databases', 'Computer Science'),
}


def add_catalogue(site: FakeMoodle) -> FakeMoodle:
    """
    `site.openable_ids` are the courses whose content Moodle gives, all others need an enrolment. The user is enrolled
    in OWN_ID.
    """
    courses = {}

    def add_to_catalogue(course_id: int, fullname: str, category: str, can_be_opened: bool = True) -> None:
        name = f'{fullname[:3]}-{course_id}'
        courses[course_id] = {
            'id': course_id,
            'fullname': fullname,
            'shortname': name,
            'idnumber': name,
            'categoryname': category,
        }
        if can_be_opened:
            site.openable_ids.add(course_id)

    def describe(course: dict) -> dict:
        return {**course, 'visible': 1, 'format': 'topics'} if course['id'] in site.openable_ids else course

    def answer_field(form: dict) -> dict:
        field, value = form['field'], form['value']
        if field in ('id', 'ids'):
            ids = [int(part) for part in value.split(',')]
            if field == 'ids' and not set(ids) <= set(courses):
                return {'exception': 'Error', 'message': 'Attempt to assign property "contextvalidated" on null'}
            found = [courses[course_id] for course_id in ids if course_id in courses]
        else:
            found = [course for course in courses.values() if course[field] == value]
        return {'courses': [describe(course) for course in found], 'warnings': []}

    def answer_search(form: dict) -> dict:
        words = form['criteriavalue'].lower().split()
        found = [course for course in courses.values() if all(word in course['fullname'].lower() for word in words)]
        start, length = int(form['page']) * int(form['perpage']), int(form['perpage'])
        return {'total': len(found), 'courses': found[start : start + length], 'warnings': []}

    def answer_contents(form: dict) -> list | dict:
        course_id = int(form['courseid'])
        if course_id in courses and course_id not in site.openable_ids:
            return moodle_error('errorcoursecontextnotvalid', 'You are not enrolled')
        return site.course_contents.get(course_id, [])

    site.openable_ids = set()
    site.add_to_catalogue = add_to_catalogue
    for course_id, (fullname, category) in CATALOGUE.items():
        add_to_catalogue(course_id, fullname, category, can_be_opened=course_id != 120)
    if all(course['id'] != OWN_ID for course in site.ws['core_enrol_get_users_courses']):
        site.add_course(OWN_ID, CATALOGUE[OWN_ID][0], [])
    site.ws['core_course_get_courses_by_field'] = answer_field
    site.ws['core_course_search_courses'] = answer_search
    site.ws['core_course_get_contents'] = answer_contents
    return site
