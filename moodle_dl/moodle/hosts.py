"Which server an address belongs to, however it is written."

from urllib.parse import urlsplit

import requests

from moodle_dl.types import MoodleURL

_LONGEST_LABEL = 63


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
    return '' if any(len(label) > _LONGEST_LABEL for label in host.split('.')) else host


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
    "Neither the scheme nor `www.` makes it another one."
    return _name_of(one) == _name_of(other)


def _name_of(moodle_url: MoodleURL) -> tuple[str, int | None, str]:
    return ascii_host(moodle_url).removeprefix('www.'), port_of(moodle_url), moodle_url.path
