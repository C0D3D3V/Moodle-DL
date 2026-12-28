"""
Each way to log in ends with save_login(). A way with a browser in between is one function for each step, and nothing
is saved before the last one. After an error the old login is still complete.
"""

from moodle_dl.core.session import Session
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.types import MoodleURL


class NoTokenInAnswerError(ValueError):
    "The answer of a login in the browser is not the one that Moodle sends to an app."


def log_in_with_password(session: Session, site: MoodleURL, username: str, password: str) -> None:
    "Raises the errors of the request, see classify_failed_login(). Moodle answers an empty name like a wrong one."
    _check_site(site)
    _check_text('username', username)
    _check_text('password', password)
    token, private_token = MoodleService(session.config, session.opts).obtain_login_token(username, password, site)
    save_login(session, site, token, private_token)


def log_in_with_sso_answer(session: Session, site: MoodleURL, address: str) -> None:
    """
    @param address: To which launch.php of Moodle leads the browser at the end, for example moodledl://token=...
    @raise ValueError: The address is damaged. NoTokenInAnswerError if it holds no token
    """
    _check_site(site)
    _check_text('address', address)
    token, private_token = MoodleService.extract_token(address) or (None, None)
    if not token:
        raise NoTokenInAnswerError('The address holds no token of a login.')
    save_login(session, site, token, private_token)


def save_login(session: Session, site: MoodleURL, token: str, private_token: str | None = None) -> None:
    "In one write. Without a private token the saved one stays."
    _check_site(site)
    if not isinstance(token, str) or not token:
        raise ValueError('token must be a text that is not empty')
    if private_token is not None:
        _check_text('private_token', private_token)
    session.config.save_login(site, token, private_token)


def _check_site(site: MoodleURL) -> None:
    if not isinstance(site, MoodleURL):
        raise ValueError('site must be a MoodleURL')


def _check_text(parameter: str, value: str) -> None:
    if not isinstance(value, str):
        raise ValueError(f'{parameter} must be a text')
