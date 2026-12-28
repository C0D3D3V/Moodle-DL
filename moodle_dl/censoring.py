"""Keeps secrets out of every text that is logged or shown."""

import re
from collections.abc import Callable
from typing import Any

CENSORED = '[censored]'

# Shorter texts are no real secrets, and replacing them would garble the log.
_MIN_SECRET_LENGTH = 8

_secrets: set[str] = set()

_END_OF_VALUE = r'&\s"\'<>#\\'
# These are secrets also if nobody has registered them.
_SECRETS_IN_ADDRESSES = re.compile(
    rf"""
    (?<=://)[^/?#\s"'<>]+(?=@)
    | (?<=tokenpluginfile\.php/)[^/?{_END_OF_VALUE}]+
    | \b(?P<name>(?:ws|private|login)?token|sesskey)(?P<equals>=|%3D)[^{_END_OF_VALUE}]+
    """,
    re.VERBOSE | re.IGNORECASE,
)
# Fields of the requests to Moodle and of its answers. `password` opens a quiz or a lesson.
_SECRET_FIELDS = {'password', 'privatetoken', 'token', 'userprivateaccesskey', 'wstoken'}


def register_secret(secret: str) -> None:
    "Replace this text in everything that is logged or reported from now on, also in URLs that a library shows."
    if len(secret) >= _MIN_SECRET_LENGTH:
        _secrets.add(secret)


def censor(text: str) -> str:
    "Replace the registered secrets, and in addresses also passwords, tokens and keys that nobody has registered."
    return _SECRETS_IN_ADDRESSES.sub(_censor_match, censor_registered(text))


def _censor_match(match: re.Match) -> str:
    return f'{match["name"]}{match["equals"]}{CENSORED}' if match['name'] else CENSORED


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
