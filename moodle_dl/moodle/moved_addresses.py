"""
Writes the addresses of a Moodle that has moved in the way of today, or as they were before. FormerAddresses decides
which ones belong to it.
"""

import re
from collections.abc import Iterator
from functools import cached_property
from itertools import permutations
from typing import Any
from urllib.parse import quote, urlsplit

from moodle_dl.moodle.former_addresses import FormerAddresses, site_of
from moodle_dl.moodle.hosts import parse_site
from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.moodle.pluginfile import parse_pluginfile_url
from moodle_dl.types import MoodleURL


class MovedAddresses:
    def __init__(self, former: FormerAddresses):
        self._former = former
        self._moodle_url = former.moodle_url
        self._former_urls = {address: parse_site(address) for address in former.addresses}

    @property
    def has_any(self) -> bool:
        return bool(self._former_urls)

    def to_current_address(self, address: str) -> str:
        """
        @return: The same page or file at the address of today. All other addresses stay as they are.
        """
        for former_url in self._former_urls.values():
            moved_address = self._move(address, former_url)
            if moved_address is not None:
                return moved_address
        return address

    def current_address_of(self, address: Any) -> Any:
        "@param address: Of a file or link in the archive, in a note or in an answer, see to_current_address()"
        moodle_file = parse_pluginfile_url(address)
        if moodle_file is None:
            return self.to_current_address(address) if isinstance(address, str) else address
        # The archive can have it with another scheme than all others.
        site = site_of(address, moodle_file)
        return (self._move(address, parse_site(site)) if self._former.is_known(site) else None) or address

    def to_current_answer(self, answer: Any) -> Any:
        """
        @param answer: Of a former address
        @return: The same with new addresses of the files. Its texts stay, because use_saved_addresses() compares them.
        """
        if isinstance(answer, dict):
            return {
                key: self.current_address_of(value) if key == 'fileurl' else self.to_current_answer(value)
                for key, value in answer.items()
            }
        return [self.to_current_answer(item) for item in answer] if isinstance(answer, list) else answer

    def with_other_addresses(self, text: str) -> Iterator[str]:
        """
        @return: What the text can have been at another time, without the text itself. After a move back, a remembered
            answer has the address of the time between.
        """
        for old, new in self._changes_of_address:
            other_text = _replace_address(text, old, new)
            if other_text != text:
                yield other_text

    @cached_property
    def _changes_of_address(self) -> list[tuple[str, str]]:
        if not self.has_any:
            return []
        changes = {}
        for old, new in permutations(sorted({*self._former.current_addresses, *self._former_urls}), 2):
            old_scheme, _, old_site = old.partition('://')
            new_scheme, _, new_site = new.partition('://')
            if old_scheme != new_scheme:
                changes[old, new] = None
            # The texts of a Moodle can have both schemes.
            if old_site != new_site:
                changes[f'//{old_site}', f'//{new_site}'] = None
        return list(changes)

    def _move(self, address: str, former_url: MoodleURL) -> str | None:
        "@return: None if the address does not belong to the former one, or already to that of today"
        path = find_path_on_moodle(address, former_url)
        if path is None or find_path_on_moodle(address, self._moodle_url) is not None:
            return None
        parts = urlsplit(address)
        folder = former_url.path.rstrip('/')
        # As it is encoded, if the folder is written in the usual way
        if parts.path.lower().startswith(f'{folder}/'.lower()):
            path = parts.path[len(folder) :].lstrip('/')
        else:
            path = quote(path)
        query = f'?{parts.query}' if parts.query else ''
        fragment = f'#{parts.fragment}' if parts.fragment else ''
        return f'{self._moodle_url.url_for_links}{path}{query}{fragment}'


def _replace_address(text: str, old: str, new: str) -> str:
    "@param old: Of a site, without a slash at the end. Also found where it is a part of another address"
    for old_form, new_form in ((old, new), (quote(old, safe=''), quote(new, safe=''))):
        # Not the beginning of a longer host or folder
        pattern = re.escape(old_form) + r'(?![\w-]|[.:]\w)'
        text = re.sub(pattern, new_form.replace('\\', r'\\'), text, flags=re.IGNORECASE)
    return text
