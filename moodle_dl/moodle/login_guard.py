"Token and password go only to the server that the user knows. A server can lead a request to any other one."

import ipaddress
import re
from collections.abc import Collection
from dataclasses import dataclass
from urllib.parse import unquote, urljoin, urlsplit

import requests
from requests.exceptions import InvalidURL
from requests.utils import urldefragauth
from yarl import URL

from moodle_dl.moodle.hosts import (
    ascii_host,
    host_and_port,
    is_other_server,
    is_same_host,
    port_of,
    without_password,
)
from moodle_dl.types import MoodleURL

# Without port 0: nobody can answer there, and requests leaves it out.
_PLAIN_SERVER = re.compile(
    r'https?://(?P<host>[a-z0-9._\-\x80-\U0010ffff]+|\[[0-9a-f:.]+\])(:(?!0+(?![0-9]))[0-9]{1,5})?(?=[/?#]|\Z)',
    re.IGNORECASE,
)
# Its first part can not be read as a scheme or as a server.
_PLAIN_RELATIVE_ADDRESS = re.compile(r'(?! |[/\\]{2})[^:\\/?#]*([/?#]|\Z)')
_ADDRESS_WITH_SCHEME = re.compile(r'[a-z][a-z0-9+.\-]*://', re.IGNORECASE)
_CONTROL_CHARACTER = re.compile(r'[\x00-\x1f\x7f]')
# As Moodle makes it, or a private one. A single word is a server too, and the window shows the servers.
LOOKS_LIKE_A_TOKEN = re.compile(r'(?<![a-z0-9])([0-9a-f]{32}|[a-z0-9]{64})(?![a-z0-9])', re.IGNORECASE)
# An address can be a parameter of an address, and then it is encoded once more.
_MOST_ENCODINGS = 5


class LoginNeededError(Exception):
    "The saved login does not help any more. Files, settings and the saved login stay."


class LoggedOutError(LoginNeededError, ValueError):
    "config.json has an address but no token, for example because another program has logged out."

    def __init__(self) -> None:
        super().__init__('Nobody is logged in. Log in with `moodle-dl --new-token`.')


class RefusedRedirectError(LoginNeededError):
    "Raised before anything is sent there. Its text has no path and no query, because both can hold a token."

    def __init__(self, explanation: str, advice: str) -> None:
        super().__init__(f'{explanation} {advice}')
        self.explanation = explanation


class MovedMoodleError(RefusedRedirectError):
    def __init__(self, host: str, is_temporary: bool = False) -> None:
        """
        @param host: Where the server leads to, with the port if it is a special one
        @param is_temporary: The server itself says that it is not for good.
        """
        if is_temporary:
            super().__init__(
                f'Your Moodle is redirecting to {host} at the moment. Nothing was sent there.',
                'If it stays like that, check the address and log in again with `moodle-dl --new-token`.',
            )
        else:
            super().__init__(
                f'Your Moodle is now probably at {host}. Nothing was sent there.',
                'Check the address, then log in again with `moodle-dl --new-token`.',
            )
        self.host = host
        self.is_temporary = is_temporary


class UnencryptedMoodleError(RefusedRedirectError):
    "A server leads from https to http, and the user has not accepted that."

    def __init__(self, address: str) -> None:
        "@param address: Where the server leads to. It is not in the text."
        super().__init__(
            'Moodle-DL stopped, because your Moodle leads to an address without encryption. Others in the same network'
            ' could read your login. Nothing was sent there.',
            'To decide about it, log in again with `moodle-dl --new-token`.',
        )
        self.address = address


class RefusedFileError(Exception):
    "The token or the cookies would have gone with the request for a file. It costs only this file."

    def __init__(self, text: str, is_led: bool) -> None:
        "@param is_led: By a redirect, so that the whole Moodle can have moved. Otherwise Moodle lists the file there."
        super().__init__(text)
        self.is_led = is_led


class FileElsewhereError(RefusedFileError):
    def __init__(self, host: str) -> None:
        super().__init__(f'The file leads to {host}. Nothing was sent there.', is_led=True)


class UnencryptedFileError(RefusedFileError):
    def __init__(self, host: str, is_led: bool, server_to_allow: str = '') -> None:
        "@param server_to_allow: As find_address_for_secrets() compares it, only if the user can allow it"
        super().__init__(
            f'The file is at {host} without encryption. Others in the same network could read your login, so nothing'
            ' was sent there.',
            is_led,
        )
        self.server_to_allow = server_to_allow


class NoServerError(ValueError):
    "Its text does not repeat what was given, because after a typing error that can be a token."

    def __init__(self, given: str, is_encrypted: bool = False) -> None:
        "@param is_encrypted: It is one, but with https, so it needs no permission."
        super().__init__('This is not a server. Write it like files.uni.example')
        self.given = given
        self.is_encrypted = is_encrypted


def read_unencrypted_server(text: str) -> str:
    """
    Reads what the user allows by the same rules as the addresses that Moodle lists.
    @param text: A host, perhaps with a port, or an address with http
    @return: The host in small letters and the port if it is not 80. Nothing else belongs to it, also not `www.`
    @raise NoServerError: Also for an address with https, which needs no permission.
    """
    address = text.strip(' \t\r\n')
    if not _ADDRESS_WITH_SCHEME.match(address):
        address = f'http://{address}'
    try:
        server = _find_server(address)
    except InvalidURL:
        raise NoServerError(text) from None
    if not server.use_http:
        raise NoServerError(text, is_encrypted=True)
    name = host_and_port(server)
    if LOOKS_LIKE_A_TOKEN.fullmatch(name):
        raise NoServerError(text)
    return name


def find_target_of_redirect(address: str, location: str) -> str:
    """
    Judges the text that the server sent before anything parses it. Clients and releases of Python repair a strange one
    in different ways, so a check of the repaired address says nothing about where the client goes.
    @param address: Of the request that was answered
    @param location: As the server sent it. An empty one leads to the same address.
    @raise InvalidURL: It is neither a plain address of a server nor a plain relative one.
    """
    if _CONTROL_CHARACTER.search(location):
        raise InvalidURL()
    if _PLAIN_SERVER.match(location):
        return location
    try:
        # The saved address can have a password for the web server.
        known_part = urldefragauth(address)
        if _PLAIN_SERVER.match(f'https:{location}'):
            return f'{urlsplit(known_part).scheme}:{location}'
        if _PLAIN_RELATIVE_ADDRESS.match(location):
            return urljoin(known_part, location)
    except ValueError:
        # Its text would repeat the address.
        pass
    raise InvalidURL()


def check_that_login_may_go_to(address: str, known_site: MoodleURL, is_temporary: bool = False) -> None:
    """
    Compare with the address that the user knows and not with the last redirect, otherwise small steps lead anywhere.
    @raise RefusedRedirectError: It is another server, or it would be the first step without encryption.
    @raise InvalidURL: Nobody knows which server that is.
    """
    target = _find_server(address)
    if _gives_up_encryption(known_site, target):
        raise UnencryptedMoodleError(address)
    if is_other_server(known_site, target):
        raise MovedMoodleError(host_and_port(target), is_temporary)


@dataclass(frozen=True)
class AddressForSecrets:
    address: str
    # As read_unencrypted_server() writes it. Only if the token goes there because the user has allowed it
    allowed_server: str = ''


def find_address_for_secrets(
    listed_address: str, known_site: MoodleURL, allowed_servers: Collection[str] | None = None
) -> AddressForSecrets:
    """
    The only place that decides about files that Moodle lists without encryption.
    @param listed_address: Of a file that is asked for with the token or the cookies
    @param allowed_servers: Of read_unencrypted_server(). The token may go there without encryption. None for a file
        that needs the cookies, because no permission counts for them
    @return: Where it is asked for
    @raise UnencryptedFileError: It is at another server without encryption, although the known one has it.
    @raise InvalidURL: Nobody knows which server that is.
    """
    listed_site = _find_server(listed_address)
    if known_site.use_http or not listed_site.use_http:
        return AddressForSecrets(listed_address)
    if not is_same_host(known_site, listed_site):
        server = host_and_port(listed_site)
        if allowed_servers is None:
            raise UnencryptedFileError(server, is_led=False)
        if server not in allowed_servers:
            raise UnencryptedFileError(server, is_led=False, server_to_allow=server)
        return AddressForSecrets(listed_address, server)
    # The web service answers there in the same run. A page can show its address to the server of a video.
    netloc = without_password(known_site.domain)
    return AddressForSecrets(urlsplit(listed_address)._replace(scheme='https', netloc=netloc).geturl())


class TokenGuard:
    "For downloads, whose address has the token. A server that repeats the whole address in a redirect passes it on."

    def __init__(self, token: str, known_sites: Collection[MoodleURL], allowed_server: str = ''):
        """
        @param known_sites: Each of them may get the token. At least one
        @param allowed_server: Of find_address_for_secrets(). Only exactly this one, so not with or without `www.`
        """
        self._token = token
        self._known_sites = known_sites
        self._allowed_server = allowed_server

    def is_token_in(self, text: str) -> bool:
        "Plain or percent encoded. In any other form, for example base64, it is not found."
        if not self._token:
            return False
        for _ in range(_MOST_ENCODINGS):
            if self._token in text:
                return True
            text = unquote(text)
        return self._token in text

    def check(self, url: str) -> None:
        """
        @raise RefusedFileError: The address has the token and leads to another server.
        @raise InvalidURL: It has the token, and nobody knows which server that is.
        """
        if not self.is_token_in(url):
            return
        target = _find_server(url)
        if self._allowed_server and host_and_port(target) == self._allowed_server:
            return
        gives_up_encryption = False
        for site in self._known_sites:
            if _gives_up_encryption(site, target):
                gives_up_encryption = True
            elif not is_other_server(site, target):
                return
        if gives_up_encryption:
            raise UnencryptedFileError(host_and_port(target), is_led=True)
        raise FileElsewhereError(host_and_port(target))


def leads_to_http(address: str) -> bool:
    "@raise InvalidURL: Nobody knows which server that is."
    return _find_server(address).use_http


def _find_server(address: str) -> MoodleURL:
    """
    Two clients can read the same strange address as two different servers. So nothing is guessed or repaired here:
    everything that is not plain is refused, and no real server needs it.
    @raise InvalidURL: Nobody knows which server that is.
    """
    match = _PLAIN_SERVER.match(address)
    try:
        if match is None:
            raise InvalidURL()
        written = URL(requests.Request('GET', match[0]).prepare().url)
        if not _is_host_unchanged(match['host'].lower(), written):
            raise InvalidURL()
        target = MoodleURL(written.scheme == 'http', written.raw_authority, '/')
        if not ascii_host(target):
            raise InvalidURL()
        # Raises an error if it is too large.
        port_of(target)
    except (requests.RequestException, ValueError):
        # Its text would repeat the address.
        raise InvalidURL() from None
    return target


def _is_host_unchanged(host: str, written: URL) -> bool:
    if host.startswith('['):
        return ipaddress.ip_address(host.strip('[]')) == ipaddress.ip_address(written.raw_host)
    return host in (written.raw_host, written.host)


def _gives_up_encryption(known_site: MoodleURL, target: MoodleURL) -> bool:
    return target.use_http and not known_site.use_http and is_same_host(known_site, target)
