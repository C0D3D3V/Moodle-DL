"""How an error is described in logs, in notifications and on the screen."""

import re
import traceback
from urllib.parse import urlsplit

import aiohttp
from requests import exceptions as requests_exceptions

from moodle_dl.censoring import censor

_ADDRESS = re.compile(r'[a-z][a-z0-9+.-]*://[^\s"\'<>()\[\]]+', re.IGNORECASE)
# requests shows the address of a failed connection without its host.
_PATH_WITH_QUERY = re.compile(r'(\burl: /[^\s?]*)\?\S*')
_ERRORS_THAT_REPEAT_THE_ADDRESS = (
    aiohttp.InvalidURL,
    requests_exceptions.InvalidSchema,
    requests_exceptions.InvalidURL,
    requests_exceptions.MissingSchema,
)


def describe_address(address: str) -> str:
    "@return: Scheme, host and path. The other parts can hold passwords, keys and the answers of a login."
    try:
        parts = urlsplit(address)
        host, port = parts.hostname, parts.port
    except ValueError:
        return 'an unreadable address'
    if parts.scheme not in ('http', 'https') or not host:
        return f'{parts.scheme}://...'
    host = f'[{host}]' if ':' in host else host
    is_shortened = parts.query or parts.fragment
    return censor(f'{parts.scheme}://{host}{f":{port}" if port else ""}{parts.path}{"?..." if is_shortened else ""}')


def shorten_addresses(text: str) -> str:
    "Censor the text, and keep only scheme, host and path of each address in it."
    text = _ADDRESS.sub(lambda match: describe_address(match.group()), text)
    return censor(_PATH_WITH_QUERY.sub(r'\1?...', text))


def describe_error(error: BaseException) -> str:
    """
    The message of the error for people. Use this and never str(), repr() or %r for an error of a request: they show
    the whole address, and repr() also the headers with the cookies.
    """
    if isinstance(error, _ERRORS_THAT_REPEAT_THE_ADDRESS):
        return f'The address is not valid ({type(error).__name__})'
    if isinstance(error, aiohttp.ClientResponseError):
        # If a header can not be read, the message quotes it as bytes.
        reason = re.split(r'\n|:?\s*b[\'"]', error.message)[0]
        return f'{error.status} {reason}: {describe_address(str(error.request_info.real_url))}'
    return shorten_addresses(str(error).strip()) or type(error).__name__


def describe_error_with_type(error: BaseException) -> str:
    return f'{type(error).__name__}: {describe_error(error)}'


def describe_traceback(error: BaseException) -> str:
    "Like traceback.format_exception(), but each error is described with describe_error()."
    descriptions = []
    described = set()
    while error is not None and id(error) not in described:
        described.add(id(error))
        stack = ''.join(traceback.format_tb(error.__traceback__))
        descriptions.append(f'Traceback (most recent call last):\n{stack}{describe_error_with_type(error)}\n')
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return '\nCaused by:\n\n'.join(descriptions)
