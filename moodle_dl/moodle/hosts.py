"Which server an address belongs to, however it is written."

from collections.abc import Hashable
from functools import lru_cache
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlsplit

import requests

from moodle_dl.types import MoodleURL

_LONGEST_LABEL = 63
_LONGEST_NAME = 253


def ascii_host(moodle_url: MoodleURL) -> str:
    """
    @return: The host as it is asked for, in small letters. Python itself has an older rule for letters outside of ASCII
        and would name another host. Empty if there can not be such a host.
    """
    try:
        address = requests.Request('GET', moodle_url.url_for_links).prepare().url
        host = urlsplit(address).hostname or ''
    except (requests.RequestException, ValueError):
        return ''
    is_too_long = len(host) > _LONGEST_NAME or any(len(label) > _LONGEST_LABEL for label in host.split('.'))
    return '' if is_too_long else host


def port_of(moodle_url: MoodleURL) -> int | None:
    "None for the one that belongs to the scheme"
    port = urlsplit(moodle_url.url_for_links).port
    return None if port == (80 if moodle_url.use_http else 443) else port


def host_and_port(moodle_url: MoodleURL) -> str:
    "For the user. The port is there only if it is a special one."
    host, port = ascii_host(moodle_url), port_of(moodle_url)
    shown_host = f'[{host}]' if ':' in host else host
    return f'{shown_host}:{port}' if port else shown_host


def is_same_moodle(one: MoodleURL, other: MoodleURL) -> bool:
    "Neither the scheme nor `www.` makes it another one. An address with a port that is no number is never the same."
    try:
        return name_of(one) == name_of(other)
    except ValueError:
        return False


def is_same_host(one: MoodleURL, other: MoodleURL) -> bool:
    "Also with or without `www.`, and at any port"
    return _comparable_host(one) == _comparable_host(other)


def is_other_server(known: MoodleURL, other: MoodleURL) -> bool:
    """
    Whether somebody else can answer there, also at another port of the same host. Neither the scheme nor `www.`
    matters.
    """
    return not is_same_host(known, other) or port_of(other) != port_of(known)


def is_same_account(one: MoodleURL, user_id: Any, other: MoodleURL, other_user_id: Any) -> bool:
    "A user id that was written into the config by hand can be a text."
    return user_id is not None and str(user_id) == str(other_user_id) and is_same_moodle(one, other)


def name_of(moodle_url: MoodleURL) -> tuple[str, int | None, str]:
    """
    Equal for all addresses of one Moodle, see is_same_moodle()
    @raise ValueError: The port is no number
    """
    return _comparable_host(moodle_url), port_of(moodle_url), moodle_url.path


def parse_site(address: str) -> MoodleURL:
    "@param address: Of the front page of a Moodle"
    scheme, _, site = address.partition('://')
    domain, _, path = site.partition('/')
    return MoodleURL(scheme.lower() == 'http', domain, f'/{path.strip("/")}/' if path.strip('/') else '/')


@lru_cache(maxsize=1000)
def name_of_address(address: str) -> Hashable | None:
    "@return: Like name_of(), None if there can be no such address"
    try:
        name = name_of(parse_site(address))
    except ValueError:
        return None
    host = name[0]
    return name if host else None


def _comparable_host(moodle_url: MoodleURL) -> str:
    host = ascii_host(moodle_url).removeprefix('www.')
    # The same number can be written in several ways.
    return str(ip_address(host)) if ':' in host else host


def with_or_without_www(site: MoodleURL) -> MoodleURL | None:
    "None if the host is a number or a name of the local network"
    host = ascii_host(site)
    if ':' in host or '.' not in host or host.replace('.', '').isdigit():
        return None
    domain = without_password(site.domain)
    other = domain[4:] if domain.lower().startswith('www.') else f'www.{domain}'
    return MoodleURL(site.use_http, other, site.path)


def without_password(domain: str) -> str:
    return domain.rpartition('@')[2]
