"""Errors of a login to a mail or chat server."""

import base64
import contextlib
import re
from collections.abc import Iterator

from moodle_dl.censoring import CENSORED


@contextlib.contextmanager
def errors_without_password(username: str, password: str) -> Iterator[None]:
    """
    A server can repeat in its answer what it got, and a login sends the password in base64. censor() does not know the
    password, so an error that contains it is replaced here, before anybody logs or shows it.
    """
    try:
        yield
    except Exception as error:
        text = str(error)
        clean_text = _pattern_of_password(username, password).sub(CENSORED, text) if password else text
        if clean_text == text:
            raise
        # Without the original error, because a traceback would show it.
        raise ConnectionError(clean_text) from None


def _pattern_of_password(username: str, password: str) -> re.Pattern:
    logins = (password, f'\0{username}\0{password}', f'{username}\0{username}\0{password}')
    # The end is padded with "=", which a server can leave out.
    encoded = [re.escape(base64.b64encode(login.encode()).decode().rstrip('=')) + '=*' for login in logins]
    # The password itself only as a whole word, because it can be as short as one letter.
    return re.compile('|'.join([*encoded, rf'(?<!\w){re.escape(password)}(?!\w)']))
