"""
Writes the addresses of a Moodle that has moved in the way of today. The student has said that it moved, so nothing is
guessed here. See core/moved_moodle.py.
"""

import re
from collections.abc import Iterable, Iterator
from typing import Any
from urllib.parse import urlsplit

from moodle_dl.moodle.hosts import ascii_host, port_of
from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.types import MoodleURL

_NOTHING = re.compile(r'(?!)')
_LONGEST_NAME_OF_A_LINK = 254


def name_of_link(address: str) -> str:
    return address[:_LONGEST_NAME_OF_A_LINK]


class AddressChange:
    def __init__(self, old: MoodleURL, new: MoodleURL):
        self.old = old
        self.new = new
        self._old_pattern = _pattern_of(old)
        # If one lies in a folder of the other, an address in the inner folder belongs to the inner one.
        is_new_inside = len(new.path) > len(old.path)
        self._new_pattern = _pattern_of(new) if is_new_inside else _NOTHING

    def apply_to(self, address: str) -> str:
        "@return: The same page or file at the new address. An address of anything else stays as it is."
        match = self._old_pattern.match(address)
        if match is None:
            return address
        new_address = self._replace(match) + address[match.end() :]
        # The host can also have pages that are not of the Moodle.
        return new_address if find_path_on_moodle(new_address, self.new) is not None else address

    def apply_to_text(self, text: str) -> str:
        "Also changes what the replace tool of Moodle changes, for example other pages of the same host"
        return self._old_pattern.sub(self._replace, text)

    def apply_to_values(self, answer: Any) -> Any:
        "@return: An answer of Moodle with new addresses of its files. Its texts stay, see FormerAddresses."
        if isinstance(answer, dict):
            return {key: self.apply_to_values(value) for key, value in answer.items()}
        if isinstance(answer, list):
            return [self.apply_to_values(value) for value in answer]
        return self.apply_to(answer) if isinstance(answer, str) else answer

    def _replace(self, match: re.Match) -> str:
        if self._new_pattern.match(match.string, match.start()):
            return match[0]
        # The texts of a Moodle can have both schemes.
        scheme = self.new.scheme if match['scheme'].lower() == self.old.scheme else match['scheme']
        return scheme + self.new.url_for_links.removeprefix(self.new.scheme).rstrip('/')


class FormerAddresses:
    "What a sync needs after a move, because the texts in the Moodle can still have an old address."

    def __init__(self, today: MoodleURL, former: Iterable[MoodleURL] = ()):
        former = [site for site in former if site.url_for_links != today.url_for_links]
        self._changes = [AddressChange(site, today) for site in former]
        self._ways_back = []
        for site in former:
            self._ways_back.append([AddressChange(today, site)])
            # At one move the texts can get the new address, at the next one they can keep it.
            if others := [AddressChange(other, site) for other in former if other is not site]:
                self._ways_back.append([AddressChange(today, site), *others])

    def __bool__(self) -> bool:
        return bool(self._changes)

    def to_present_address(self, address: str) -> str:
        for change in self._changes:
            address = change.apply_to(address)
        return address

    def texts_before(self, text: str) -> Iterator[str]:
        "What the text was at each former address, if only its addresses have changed"
        for changes in self._ways_back:
            text_before = text
            for change in changes:
                text_before = change.apply_to_text(text_before)
            yield text_before


def _pattern_of(site: MoodleURL) -> re.Pattern:
    "Finds the beginning of an address of the site, however its host is written, see is_same_moodle()."
    try:
        names = {ascii_host(site), urlsplit(site.url_for_links).hostname or ''}
        port = port_of(site)
    except ValueError:
        return _NOTHING
    if '' in names:
        return _NOTHING
    hosts = '|'.join(re.escape(f'[{name}]' if ':' in name else name.removeprefix('www.')) for name in names)
    folder = site.path.rstrip('/')
    return re.compile(
        rf'(?P<scheme>https?://)(?:www\.)?(?:{hosts}){f":{port}" if port else "(?::80|:443)?"}{re.escape(folder)}'
        # Not the beginning of a longer host, port or folder
        r'(?![\w@-]|[.:]\w)',
        re.IGNORECASE,
    )
