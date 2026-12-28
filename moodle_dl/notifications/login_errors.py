"""What is said when a login to a mail or chat server fails."""

import contextlib
import smtplib
from collections.abc import Iterator

# RFC 4954. The server could not check the login, and it may work later.
_FIRST_PASSING_CODE, _LAST_PASSING_CODE = 400, 499


class LoginError(ConnectionError):
    "Its text never contains what the server answered."


@contextlib.contextmanager
def describe_failed_login(server: str) -> Iterator[None]:
    """
    A server can repeat in its answer what it got, and a login sends the password in many forms, for example in base64.
    So every error in this block is replaced by a LoginError that only says what we know ourselves.
    @param server: What the user calls it, for example "mail server"
    """
    try:
        yield
    except LoginError:
        raise
    except Exception as error:
        # Without the original error, because a traceback would show it.
        raise LoginError(_describe(error, server)) from None


def _describe(error: Exception, server: str) -> str:
    if isinstance(error, smtplib.SMTPResponseException):
        if _FIRST_PASSING_CODE <= error.smtp_code <= _LAST_PASSING_CODE:
            return f'The {server} could not check the login ({error.smtp_code}). Try again later.'
        return refused_login(server, f' ({error.smtp_code})')
    if isinstance(error, UnicodeError):
        return f'The user name or the password has characters that the {server} can not take.'
    if isinstance(error, smtplib.SMTPException) and not isinstance(error, smtplib.SMTPServerDisconnected):
        return no_known_login(server)
    return f'The connection to the {server} broke during the login ({type(error).__name__}).'


def refused_login(server: str, code: str = '') -> str:
    return (
        f'The {server} refused the login{code}. Check the user name and the password.'
        ' Some services need a password that you make there for this program.'
    )


def no_known_login(server: str) -> str:
    return f'The {server} offers no way to log in that Moodle-DL knows.'
