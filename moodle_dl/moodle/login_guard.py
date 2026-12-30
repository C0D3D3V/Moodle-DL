"Token and password go only to the server that the user knows. A server can lead a request to any other one."

from collections.abc import Collection
from urllib.parse import unquote, urlsplit

import requests
from requests.exceptions import InvalidURL

from moodle_dl.moodle.hosts import ascii_host, host_and_port, is_other_server, is_same_host
from moodle_dl.types import MoodleURL


class LoginNeededError(Exception):
    "The saved login does not help any more. Files, settings and the saved login stay."


class RefusedRedirectError(LoginNeededError):
    "Raised before anything is sent there. Its text has no path and no query, because both can hold a token."


class MovedMoodleError(RefusedRedirectError):
    def __init__(self, host: str) -> None:
        "@param host: Where the server leads to, with the port if it is a special one"
        super().__init__(
            f'Your Moodle is now probably at {host}. Nothing was sent there. Check the address, then log in again with'
            ' `moodle-dl --new-token`.'
        )
        self.host = host


class UnencryptedMoodleError(RefusedRedirectError):
    "A server leads from https to http, and the user has not accepted that."

    def __init__(self, address: str) -> None:
        "@param address: Where the server leads to. It is not in the text."
        super().__init__(
            'Moodle-DL stopped, because your Moodle leads to an address without encryption. Others in the same network'
            ' could read your login. Nothing was sent there. To decide about it, log in again with'
            ' `moodle-dl --new-token`.'
        )
        self.address = address


def check_that_login_may_go_to(address: str, known_site: MoodleURL) -> None:
    """
    Compare with the address that the user knows and not with the last redirect, otherwise small steps lead anywhere.
    @raise RefusedRedirectError: It is another server, or it would be the first step without encryption.
    @raise InvalidURL: Nobody knows which server that is.
    """
    try:
        # Libraries read a strange address in different ways. This is how it would be sent.
        parts = urlsplit(requests.Request('GET', address).prepare().url)
        target = MoodleURL(parts.scheme == 'http', parts.netloc, '/')
        if parts.scheme not in ('http', 'https'):
            # No client sends a request there.
            return
        if not ascii_host(target):
            raise InvalidURL()
        gives_up_encryption = target.use_http and not known_site.use_http and is_same_host(known_site, target)
        if not gives_up_encryption and is_other_server(known_site, target):
            raise MovedMoodleError(host_and_port(target))
    except (requests.RequestException, ValueError):
        # Its text would repeat the address.
        raise InvalidURL() from None
    if gives_up_encryption:
        raise UnencryptedMoodleError(address)


class TokenGuard:
    "For downloads, whose address has the token. A server that repeats the whole address in a redirect passes it on."

    def __init__(self, token: str, known_sites: Collection[MoodleURL]):
        "@param known_sites: Each of them may get the token. At least one"
        self._token = token
        self._known_sites = known_sites

    def check(self, url: str) -> None:
        "@raise RefusedRedirectError: The address has the token and leads to another server."
        if not self._token or self._token not in unquote(url):
            return
        refusals = []
        for site in self._known_sites:
            try:
                check_that_login_may_go_to(url, site)
                return
            except RefusedRedirectError as error:
                refusals.append(error)
        raise refusals[0]
