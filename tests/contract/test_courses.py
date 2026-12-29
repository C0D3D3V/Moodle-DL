"""Courses and sections are the same in every way, and Moodle is asked for no more than needed."""

import pytest

from tests.conftest import write_config
from tests.fake_moodle import moodle_error, section

NAMES_ONLY = {
    'options[0][name]': 'excludemodules',
    'options[0][value]': 'true',
    'options[1][name]': 'excludecontents',
    'options[1][value]': 'true',
}


@pytest.fixture
def two_courses(fake_moodle):
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', []), section(12, 'Week 2', [])])
    fake_moodle.add_course(102, 'Analysis', [section(21, 'Introduction', []), section(22, 'Limits', [])])
    return fake_moodle


def test_courses(way, workdir, two_courses):
    write_config(workdir, two_courses)

    assert way.names_of_courses() == ['Linear Algebra', 'Analysis']

    assert [call['userid'] for call in two_courses.calls_of('core_enrol_get_users_courses')] == ['7']
    assert len(two_courses.calls_of('core_webservice_get_site_info')) == 1


def test_courses_keep_their_letters_in_the_list(way, workdir, fake_moodle):
    fake_moodle.add_course(101, '\u00dcbungen: Algebra', [])
    write_config(workdir, fake_moodle, restricted_filenames=True)

    assert way.names_of_courses() == ['\u00dcbungen\uff1a Algebra']


def test_sections_are_asked_for_without_their_content(way, workdir, two_courses):
    write_config(workdir, two_courses)

    assert way.names_of_sections(102, 2) == ['Introduction', 'Limits']

    [call] = two_courses.calls_of('core_course_get_contents')
    assert call['courseid'] == '102'
    assert {key: value for key, value in call.items() if key.startswith('options')} == NAMES_ONLY
    assert len(two_courses.calls_of('core_webservice_get_site_info')) == 1


def test_user_and_version_in_the_config_help_if_the_moodle_can_not_tell_them(way, workdir, two_courses):
    two_courses.ws['core_webservice_get_site_info'] = moodle_error('codingerror', 'Broken')
    write_config(workdir, two_courses, userid=99, version='2024100700')

    assert way.names_of_sections(101, 1) == ['Week 1', 'Week 2']

    [call] = two_courses.calls_of('core_course_get_contents')
    assert NAMES_ONLY.items() <= call.items()
    assert {call['userid'] for call in two_courses.calls_of('core_enrol_get_users_courses')} <= {'99'}
