"""A whole login like the one of the command line and the window, without their questions."""

from moodle_dl.core.login import check_password, check_token, save_checked_login
from moodle_dl.core.session import Session
from moodle_dl.core.web_login import WebLogin, check_web_answer
from moodle_dl.types import MoodleURL


def log_in_with_token(session: Session, site: MoodleURL, token: str, private_token: str | None = None) -> None:
    save_checked_login(session, check_token(session, site, token, private_token))


def log_in_with_password(session: Session, site: MoodleURL, username: str, password: str) -> None:
    save_checked_login(session, check_password(session, site, username, password))


def log_in_with_web_answer(session: Session, web_login: WebLogin, answer: str) -> None:
    save_checked_login(session, check_web_answer(session, web_login, answer))
    web_login.end()
