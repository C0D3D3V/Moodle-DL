"""The functions of moodle_dl.core refuse wrong arguments, and a session asks Moodle again only after a new login."""

import json

import pytest
from werkzeug import Response

from moodle_dl.core.courses import fetch_all_visible_courses, fetch_courses, fetch_sections
from moodle_dl.core.login import check_password, check_token
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import SiteCheck, check_site
from moodle_dl.core.web_login import WebLogin, check_web_answer
from moodle_dl.moodle.request_helper import BadStatusError, RequestRejectedError
from moodle_dl.types import MoodleURL
from tests.fake_moodle import moodle_error
from tests.logins import log_in_with_password, log_in_with_token

SITE = MoodleURL(False, 'moodle.invalid', '/')
WEB_LOGIN = WebLogin(SiteCheck(SITE, 'https://moodle.invalid', 'Fake Moodle'))


@pytest.fixture
def session(configured):
    config, opts = configured
    return Session(opts, config)


@pytest.mark.parametrize(
    ('function', 'arguments', 'parameter'),
    [
        (check_password, ('https://moodle.invalid', 'student', 'x'), 'site'),
        (check_password, (SITE, None, 'x'), 'username'),
        (check_password, (SITE, 'student', None), 'password'),
        (check_site, (None,), 'address'),
        (check_web_answer, (None, 'moodlemobile://token='), 'web_login'),
        (check_web_answer, (WEB_LOGIN, None), 'answer'),
        (check_token, (None, 'token'), 'site'),
        (check_token, (SITE, ''), 'token'),
        (check_token, (SITE, None), 'token'),
        (check_token, (SITE, 'token', 5), 'private_token'),
        (fetch_sections, (0,), 'course_id'),
        (fetch_sections, ('101',), 'course_id'),
        (fetch_sections, (True,), 'course_id'),
    ],
)
def test_a_wrong_argument_is_named_and_changes_nothing(session, workdir, fake_moodle, function, arguments, parameter):
    before = (workdir / 'config.json').read_bytes()

    with pytest.raises(ValueError, match=f'^{parameter} must be'):
        function(session, *arguments)

    assert (workdir / 'config.json').read_bytes() == before
    assert fake_moodle.requests == []


def test_without_a_login_moodle_is_not_asked(session, fake_moodle):
    session.config.remove_property('token')

    with pytest.raises(ValueError, match='Nobody is logged in'):
        fetch_courses(session)

    assert fake_moodle.requests == []


def test_a_new_login_is_used_by_the_same_session(session, fake_moodle):
    site = session.config.get_moodle_URL()
    old_client, _ = session.connect()
    is_kept = session.connect()[0] is old_client
    fake_moodle.user_id = 8
    fake_moodle.accepted_tokens.add('tokenofanotheruser')

    log_in_with_token(session, site, 'tokenofanotheruser')
    new_client, user_id = session.connect()

    assert is_kept
    assert new_client.client.token == 'tokenofanotheruser'
    assert user_id == 8


def test_the_same_token_at_another_address_is_another_login(session, fake_moodle):
    old_client, _ = session.connect()
    other_site = MoodleURL(True, fake_moodle.domain.replace('127.0.0.1', 'localhost'), '/')

    session.config.save_login(other_site, session.config.get_token(), None, 7, 2024100700)

    assert old_client.client.url_base != other_site.url_base
    assert session.connect()[0].client.url_base == other_site.url_base


def with_saved_account(session) -> None:
    session.config.set_property('userid', 99)
    session.config.set_property('version', 2014111000)


def test_an_update_of_the_moodle_is_noticed_and_not_written_into_the_config(session, workdir, fake_moodle):
    with_saved_account(session)
    before = (workdir / 'config.json').read_bytes()
    fake_moodle.site_version = '2026042000'

    core_handler, user_id = session.connect()

    assert (core_handler.version, user_id) == (2026042000, 7)
    assert (workdir / 'config.json').read_bytes() == before


FAULTS_OF_ONE_FUNCTION = {
    'an error of its own': moodle_error('invalidresponse', 'Invalid response value detected'),
    'a server error': lambda _form: Response('Error', 500),
    'a web page': lambda _form: Response('<html>Blocked</html>'),
    'an answer without an account': {},
    'an answer of another type': [],
    'a function that the service of the token does not have': moodle_error(
        'accessexception', 'Access control exception'
    ),
}


@pytest.mark.parametrize('answer', FAULTS_OF_ONE_FUNCTION.values(), ids=FAULTS_OF_ONE_FUNCTION)
def test_the_saved_account_helps_if_only_this_function_fails(session, fake_moodle, caplog, answer):
    with_saved_account(session)
    fake_moodle.ws['core_webservice_get_site_info'] = answer

    core_handler, user_id = session.connect()

    assert (core_handler.version, user_id) == (2014111000, 99)
    assert 'the user id and the version in config.json are used' in caplog.text


ENDS_OF_A_RUN = {
    'expired token': moodle_error('invalidtoken', 'Invalid token - token expired'),
    'maintenance': moodle_error('sitemaintenance', 'Later'),
    'maintenance of the server': lambda _form: Response('Later', 503),
    'needs the browser': moodle_error('sitepolicynotagreed', 'Agree first'),
}


@pytest.mark.parametrize('answer', ENDS_OF_A_RUN.values(), ids=ENDS_OF_A_RUN)
def test_the_saved_account_hides_no_problem_of_all_functions(session, fake_moodle, answer):
    with_saved_account(session)
    fake_moodle.ws['core_webservice_get_site_info'] = answer

    with pytest.raises((RequestRejectedError, BadStatusError)):
        session.connect()


@pytest.mark.parametrize('version', [None, [2024100700], 'any text'])
def test_without_a_usable_version_in_the_config_the_fault_ends_the_run(session, fake_moodle, version):
    session.config.set_property('userid', 7)
    session.config.set_property('version', version)
    fake_moodle.ws['core_webservice_get_site_info'] = moodle_error('codingerror', 'Broken')

    with pytest.raises(RequestRejectedError):
        session.connect()


@pytest.mark.parametrize('answer', [{}, [], {'token': None}, {'token': ''}, {'token': 5}, {'token': ['x']}], ids=str)
def test_an_answer_without_a_usable_token_is_no_login(session, fake_moodle, answer):
    old_token = session.config.get_token()
    fake_moodle._handle_login = lambda _request: fake_moodle._json(answer)

    with pytest.raises(RuntimeError, match='No token was received'):
        log_in_with_password(session, session.config.get_moodle_URL(), 'student', 'x')

    assert session.config.get_token() == old_token


@pytest.mark.parametrize('private_token', [None, False, 5])
def test_an_unusable_private_token_does_not_refuse_the_login(session, fake_moodle, private_token):
    fake_moodle._handle_login = lambda _request: fake_moodle._json({'token': 'new', 'privatetoken': private_token})
    fake_moodle.accepted_tokens.add('new')

    log_in_with_password(session, session.config.get_moodle_URL(), 'student', 'x')

    assert session.config.get_token() == 'new'
    assert session.config.get_privatetoken() is None


def test_all_visible_courses_are_returned_and_the_answer_is_saved(session, workdir, fake_moodle):
    answer = {'courses': [{'id': 5, 'fullname': 'Open', 'visible': 1}, {'id': 6, 'fullname': 'Hidden', 'visible': 0}]}
    fake_moodle.ws['core_course_get_courses_by_field'] = answer

    courses = fetch_all_visible_courses(session)

    assert [course.fullname for course in courses] == ['Open']
    assert json.loads((workdir / 'all_courses.json').read_text(encoding='utf-8')) == answer


@pytest.mark.parametrize('function', [fetch_courses, fetch_all_visible_courses])
def test_courses_keep_their_letters_in_the_list(session, fake_moodle, function):
    fake_moodle.add_course(101, '\u00dcbungen', [])
    fake_moodle.ws['core_course_get_courses_by_field'] = {'courses': fake_moodle.ws['core_enrol_get_users_courses']}
    session.config.set_property('restricted_filenames', True)

    assert [course.fullname for course in function(session)] == ['\u00dcbungen']


def answer_with_courses(fake_moodle, courses) -> None:
    fake_moodle.ws['core_enrol_get_users_courses'] = courses
    fake_moodle.ws['core_course_get_courses_by_field'] = {'courses': courses}


@pytest.mark.parametrize('function', [fetch_courses, fetch_all_visible_courses])
def test_a_broken_course_costs_only_itself(session, fake_moodle, caplog, function):
    good = {'id': 101, 'fullname': 'Analysis', 'visible': 1}
    answer_with_courses(fake_moodle, [None, {'fullname': 'Without an id', 'visible': 1}, {**good, 'id': True}, good])

    courses = function(session)

    assert [(course.id, course.fullname) for course in courses] == [(101, 'Analysis')]
    assert 'Moodle lists courses without a usable id. They are left out: 3' in caplog.text


@pytest.mark.parametrize('answer', [None, 'text'])
@pytest.mark.parametrize('function', [fetch_courses, fetch_all_visible_courses])
def test_an_answer_that_is_no_list_of_courses_is_named(session, fake_moodle, function, answer):
    answer_with_courses(fake_moodle, answer)

    with pytest.raises(RuntimeError, match='Moodle did not answer with a list of courses'):
        function(session)
