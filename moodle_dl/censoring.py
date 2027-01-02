"""Keeps secrets out of every text that is logged or shown."""

import logging
import re
from collections.abc import Callable
from typing import Any

from requests.utils import requote_uri

# For all about a program of the user. Sentry gets nothing of it, because arguments, paths and output can hold secrets
# of other programs, which censor() does not know.
PROGRAM_LOG = logging.getLogger('moodle_dl.programs_of_the_user')

CENSORED = '[censored]'

# Shorter texts are no real secrets, and replacing them would garble the log.
_MIN_SECRET_LENGTH = 8

_secrets: set[str] = set()

# Fields of the requests to Moodle and of its answers. `password` opens a quiz or a lesson.
_SECRET_FIELDS = {'password', 'privatetoken', 'token', 'userprivateaccesskey', 'wstoken'}

_END_OF_VALUE = r'&\s"\'<>#\\'
# These are secrets also if nobody has registered them. The patterns run on every line of the log and on whole answers
# of a server, so none may read a long text again from each of its positions.
_UNREGISTERED_SECRETS = re.compile(
    rf"""
    (?<=://)[^/?#\s"'<>]+(?=@)
    | (?P<name>\b(?:\w*token(?:=|%3D)|sesskey(?:=|%3D)))[^{_END_OF_VALUE}]+
    | (?P<folder>tokenpluginfile\.php(?:\\?/|%2F)|rss/file\.php/\d{{1,20}}/)[^/?%{_END_OF_VALUE}]+
    | (?P<field>
        ["'](?:\w*token|sesskey|MoodleSession\w*|{"|".join(sorted(_SECRET_FIELDS))})\\?["']\s{{0,5}}:\s{{0,5}}\\?["']
      )(?:
        # JSON inside of another text ends with \" and not with "
        (?<=\\["'])[^"'\\]+
        | (?<=[^\\]")(?:[^"\\]|\\.)+
        | (?<=[^\\]')(?:[^'\\]|\\.)+
      )
    | (?P<session>\bMoodleSession\w*=)[^;{_END_OF_VALUE}]+
    | (?P<header>\b(?:Set-)?Cookie['"]?:[ \t]{{0,5}}b?['"]?)(?=[^\s=;,'"]{{1,100}}=)[^\r\n\\]+
    """,
    re.VERBOSE | re.IGNORECASE,
)


def register_secret(secret: str) -> None:
    "Replace this text in everything that is logged or reported from now on, also in URLs that a library shows."
    if len(secret) >= _MIN_SECRET_LENGTH:
        _secrets.add(secret)


def register_webhook(url: str) -> None:
    "Its path is the secret. Without the query, because a text can show the path alone or with another query."
    for form in (url, requote_uri(url)):
        address = re.split(r'[?#]', form, maxsplit=1)[0]
        host_and_path = address.partition('://')[2] or address
        register_secret(host_and_path.partition('/')[2].strip('/ '))


def censor(text: str) -> str:
    "Replace the registered secrets, and also cookies and the passwords, tokens and keys in addresses."
    return _UNREGISTERED_SECRETS.sub(_censor_match, censor_registered(text))


def _censor_match(match: re.Match) -> str:
    kept = match['name'] or match['folder'] or match['field'] or match['session'] or match['header'] or ''
    return kept + CENSORED


def censor_registered(text: str) -> str:
    # Longest first, so that a secret that contains another one is replaced as a whole.
    for secret in sorted(_secrets, key=len, reverse=True):
        text = text.replace(secret, CENSORED)
    return text


def censor_nested(value: Any, censor_text: Callable[[str], str] = censor) -> Any:
    "Censor every text in nested dicts and lists, for example in a Sentry event."
    if isinstance(value, str):
        return censor_text(value)
    if isinstance(value, dict):
        return {key: censor_nested(item, censor_text) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [censor_nested(item, censor_text) for item in value]
    return value


def censor_fields(value: Any, more_secret_fields: frozenset[str] = frozenset()) -> Any:
    "Like censor_nested(), and also censor the values of the fields of Moodle that hold a secret."
    if isinstance(value, dict):
        return {
            key: CENSORED
            if item and (key in _SECRET_FIELDS or key in more_secret_fields)
            else censor_fields(item, more_secret_fields)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [censor_fields(item, more_secret_fields) for item in value]
    return censor(value) if isinstance(value, str) else value
