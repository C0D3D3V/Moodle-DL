"""The site tells which functions it offers. What is missing there is logged, and what is normal is not."""

import logging

import pytest

from tests.conftest import load_configured, sync
from tests.fake_moodle import EMPTY_MOD_LISTINGS, add_course_with_two_files, moodle_error, section

CORE_FUNCTIONS = {'core_webservice_get_site_info', 'core_enrol_get_users_courses', 'core_course_get_contents'}
WORKSHOPS = 'mod_workshop_get_workshops_by_courses'


@pytest.fixture
def site(fake_moodle):
    add_course_with_two_files(fake_moodle, b'%PDF')
    fake_moodle.offered_functions = CORE_FUNCTIONS | set(EMPTY_MOD_LISTINGS)
    return fake_moodle


@pytest.fixture
def configured(workdir, site):
    return load_configured(workdir, site, download_calendars=True)


def warnings_about_functions(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING and 'does not offer the function' in record.getMessage()
    ]


def test_a_complete_site_is_not_mentioned(site, configured, caplog):
    sync(*configured)

    assert warnings_about_functions(caplog) == []
    assert len(site.calls_of('core_calendar_get_calendar_events')) == 1


def test_a_missing_function_is_named_once(site, configured, caplog):
    site.offered_functions.remove('core_course_get_contents')
    site.add_course(102, 'Analysis', [section(21, 'Week 1', [])])

    sync(*configured)

    assert len(site.calls_of('core_course_get_contents')) == 2
    [warning] = warnings_about_functions(caplog)
    assert 'core_course_get_contents' in warning


def test_a_site_without_a_type_of_activity_is_normal(site, configured, caplog):
    site.offered_functions.remove(WORKSHOPS)
    site.ws[WORKSHOPS] = moodle_error('invalidrecord', 'Can not find data record in external_functions')

    _, failed = sync(*configured)

    assert len(site.downloads) == 2
    assert failed == []
    assert site.calls_of(WORKSHOPS) == []
    assert warnings_about_functions(caplog) == []


def test_closed_functions_of_an_activity_in_a_course_are_named(site, configured, caplog):
    site.offered_functions.remove(WORKSHOPS)
    site.add_course(102, 'Analysis', [section(21, 'Week 1', [{'id': 9, 'name': 'Peer', 'modname': 'workshop'}])])

    sync(*configured)

    assert len(site.calls_of(WORKSHOPS)) == 1
    [warning] = warnings_about_functions(caplog)
    assert WORKSHOPS in warning


@pytest.mark.parametrize('functions', [None, [], 'all', [None, {'name': 7}]], ids=str)
def test_a_site_that_does_not_tell_its_functions_is_asked_for_all(site, configured, caplog, functions):
    answer = site.ws['core_webservice_get_site_info']
    site.ws['core_webservice_get_site_info'] = lambda form: {**answer(form), 'functions': functions}

    _, failed = sync(*configured)

    assert failed == []
    assert len(site.calls_of(WORKSHOPS)) == 1
    assert warnings_about_functions(caplog) == []
