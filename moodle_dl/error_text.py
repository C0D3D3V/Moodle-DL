"""How an error is described in logs, in notifications and on the screen."""

import re
import traceback
from urllib.parse import urlsplit

import aiohttp
from requests import exceptions as requests_exceptions

from moodle_dl.censoring import censor

# Without its limit, the length of the scheme would make the search slow for a long text without spaces.
_ADDRESS = re.compile(r'[a-z][a-z0-9+-]{0,30}://[^\s"\'<>]+', re.IGNORECASE)
_PUNCTUATION_AFTER_AN_ADDRESS = ')]},;:'
# requests shows the address of a failed connection without its host.
_PATH_WITH_QUERY = re.compile(r'(\burl: /[^\s?]*)\?(\S*)')
_SCHEMES_WITH_HOST = ('http', 'https', 'socks4', 'socks4a', 'socks5', 'socks5h')
# They say which call failed or which page was asked for, and hold no secret.
_HARMLESS_PARAMETER = re.compile(r'wsfunction=\w{1,100}|id=\d{1,20}')
_ERRORS_THAT_REPEAT_THE_ADDRESS = (
    aiohttp.InvalidURL,
    requests_exceptions.InvalidSchema,
    requests_exceptions.InvalidURL,
    requests_exceptions.MissingSchema,
)


def describe_address(address: str) -> str:
    """
    @return: Scheme, host, path and the harmless parameters. The other parts can hold passwords, keys and the answers
        of a login.
    """
    try:
        parts = urlsplit(address)
        host, port = parts.hostname, parts.port
    except ValueError:
        return 'an unreadable address'
    if parts.scheme not in _SCHEMES_WITH_HOST or not host:
        return f'{parts.scheme}://...'
    host = f'[{host}]' if ':' in host else host
    query = _shorten_query(parts.query, is_shortened=bool(parts.fragment))
    return censor(f'{parts.scheme}://{host}{f":{port}" if port else ""}{parts.path}{query}')


def _shorten_query(query: str, is_shortened: bool = False) -> str:
    parameters = query.split('&') if query else []
    shown = [parameter for parameter in parameters if _HARMLESS_PARAMETER.fullmatch(parameter)]
    if is_shortened or len(shown) < len(parameters):
        shown.append('...')
    return '?' + '&'.join(shown) if shown else ''


def _describe_found_address(match: re.Match) -> str:
    address = match.group().rstrip(_PUNCTUATION_AFTER_AN_ADDRESS)
    return describe_address(address) + match.group()[len(address) :]


def shorten_addresses(text: str) -> str:
    "Censor the text, and describe each address in it with describe_address()."
    text = _ADDRESS.sub(_describe_found_address, text)
    return censor(_PATH_WITH_QUERY.sub(lambda match: match[1] + _shorten_query(match[2]), text))


def describe_error(error: BaseException) -> str:
    """
    The message of the error for people. Use this and never str(), repr() or %r for an error of a request: they show
    the whole address, and repr() also the headers with the cookies. It never raises an error itself.
    """
    try:
        return _describe_error(error) or type(error).__name__
    except Exception:
        return type(error).__name__


def _describe_error(error: BaseException) -> str:
    if isinstance(error, _ERRORS_THAT_REPEAT_THE_ADDRESS):
        return f'The address is not valid ({type(error).__name__})'
    if isinstance(error, aiohttp.ClientResponseError):
        # If a header can not be read, the message quotes it.
        reason = re.split(r'\n|[ :]b?["\']', error.message, maxsplit=1)[0].rstrip(' :')
        status = f'{error.status} ' if error.status else ''
        return f'{status}{reason or type(error).__name__}: {describe_address(str(error.request_info.real_url))}'
    return shorten_addresses(str(error).strip())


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
