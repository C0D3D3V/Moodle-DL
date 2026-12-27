"""Keeps secrets out of every text that is logged or shown."""

from typing import Any

# Shorter texts are no real secrets, and replacing them would garble the log.
_MIN_SECRET_LENGTH = 8

_secrets: set[str] = set()


def register_secret(secret: str) -> None:
    "Replace this text in everything that is logged or reported from now on, also in URLs that a library shows."
    if len(secret) >= _MIN_SECRET_LENGTH:
        _secrets.add(secret)


def censor(text: str) -> str:
    # Longest first, so that a secret that contains another one is replaced as a whole.
    for secret in sorted(_secrets, key=len, reverse=True):
        text = text.replace(secret, '[censored]')
    return text


def censor_nested(value: Any) -> Any:
    "Censor every text in nested dicts and lists, for example in a Sentry event."
    if isinstance(value, str):
        return censor(value)
    if isinstance(value, dict):
        return {key: censor_nested(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [censor_nested(item) for item in value]
    return value
