"""The functions of moodle_dl.core refuse wrong arguments, and a session asks Moodle again only after a new login."""

import pytest

from moodle_dl.core.courses import fetch_courses, fetch_sections
from moodle_dl.core.login import log_in_with_password, log_in_with_sso_answer, save_login
from moodle_dl.core.session import Session
from moodle_dl.types import MoodleURL

SITE = MoodleURL(False, 'moodle.invalid', '/')


@pytest.fixture
def session(configured):
    config, opts = configured
    return Session(opts, config)


@pytest.mark.parametrize(
    ('function', 'arguments', 'parameter'),
    [
        (log_in_with_password, ('https://moodle.invalid', 'student', 'x'), 'site'),
        (log_in_with_password, (SITE, None, 'x'), 'username'),
        (log_in_with_password, (SITE, 'student', None), 'password'),
        (log_in_with_sso_answer, (None, 'moodledl://token='), 'site'),
        (log_in_with_sso_answer, (SITE, None), 'address'),
        (save_login, (None, 'token'), 'site'),
        (save_login, (SITE, ''), 'token'),
        (save_login, (SITE, None), 'token'),
        (save_login, (SITE, 'token', 5), 'private_token'),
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

    with pytest.raises(ValueError, match='Not yet configured'):
        fetch_courses(session)

    assert fake_moodle.requests == []


def test_a_new_login_is_used_by_the_same_session(session, fake_moodle):
    site = session.config.get_moodle_URL()
    old_client, _ = session.connect()
    is_kept = session.connect()[0] is old_client
    fake_moodle.user_id = 8

    save_login(session, site, 'tokenofanotheruser')
    session.config.set_property('userid', 8)
    session.config.set_property('version', 2024100700)
    new_client, user_id = session.connect()

    assert is_kept
    assert new_client.client.token == 'tokenofanotheruser'
    assert user_id == 8
