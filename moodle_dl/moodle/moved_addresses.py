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

from moodle_dl.moodle.former_addresses import FormerAddresses, parse_site, site_of
from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.moodle.pluginfile import parse_pluginfile_url
from moodle_dl.moodle.quiz_list import NAME_OF_NOTE as NOTE_OF_QUIZZES
from moodle_dl.types import File, MoodleURL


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
        @return: The same page or file at the address of today. An address that leads to something else here, or maybe
            to nothing, stays as it is, like all others.
        """
        for site, former_url in self._former_urls.items():
            moved_address = self._move(address, former_url)
            if moved_address is not None and self._former.is_same_target(
                site, address, _path_below(former_url, address)
            ):
                return moved_address
        return address

    def current_address_of(self, file: File, address: str | None = None) -> str:
        """
        @param file: Of the archive, or noted in an earlier run
        @param address: Another way to write its address
        @return: Where this Moodle has the file or the link of the same activity now. The old address if nobody knows
            that for sure
        """
        address = file.content_fileurl if address is None else address
        if not isinstance(address, str) or file.has_instance_id:
            return address
        moodle_file = parse_pluginfile_url(address)
        if moodle_file is not None:
            is_same = self._former.is_same_activity(site_of(address, moodle_file), file.module_id)
            return self._to_current_file(address) if is_same else address
        for site, former_url in self._former_urls.items():
            moved_address = self._move(address, former_url)
            if (
                moved_address is not None
                and self._former.is_same_activity(site, file.module_id)
                and self._former.can_be_same_target(site, address, _path_below(former_url, address))
            ):
                return moved_address
        return address

    def to_current_answer(self, site_url: str, module_id: int, request: str, answer: dict) -> dict | None:
        """
        @param answer: What a former address told, see FormerAddresses.has_same_answer()
        @return: The same with new addresses of the files, None if it is about something else. Its texts stay, because
            use_saved_addresses() compares them.
        """
        if request == NOTE_OF_QUIZZES and not self._former.has_same_quizzes(site_url, module_id, answer):
            return None
        return self._to_current_files(answer)

    def with_saved_addresses(self, link: str) -> Iterator[str]:
        "@return: What a link can have been at another time, without the link itself and what leads to something else"
        for other_link in self.with_other_addresses(link):
            leads_elsewhere = any(
                not self._former.can_be_same_target(site, other_link, path)
                for site, former_url in self._former_urls.items()
                if (path := find_path_on_moodle(other_link, former_url)) is not None
            )
            if not leads_elsewhere:
                yield other_link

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
        for old, new in permutations(sorted(self._former.current_addresses.union(self._former_urls)), 2):
            old_scheme, _, old_site = old.partition('://')
            new_scheme, _, new_site = new.partition('://')
            if old_scheme != new_scheme:
                changes[old, new] = None
            # The texts of a Moodle can have both schemes.
            if old_site != new_site:
                changes[f'//{old_site}', f'//{new_site}'] = None
        return list(changes)

    def _to_current_files(self, answer: Any) -> Any:
        if isinstance(answer, dict):
            return {
                key: self._to_current_file(value) if key == 'fileurl' else self._to_current_files(value)
                for key, value in answer.items()
            }
        return [self._to_current_files(item) for item in answer] if isinstance(answer, list) else answer

    def _to_current_file(self, address: Any) -> Any:
        moodle_file = parse_pluginfile_url(address)
        if moodle_file is None:
            return address
        site = site_of(address, moodle_file)
        return (self._move(address, parse_site(site)) if self._former.is_known(site) else None) or address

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


def _path_below(moodle_url: MoodleURL, address: str) -> str:
    return find_path_on_moodle(address, moodle_url) or ''


def _replace_address(text: str, old: str, new: str) -> str:
    "@param old: Of a site, without a slash at the end. Also found where it is a part of another address"
    for old_form, new_form in ((old, new), (quote(old, safe=''), quote(new, safe=''))):
        # Not the beginning of a longer host or folder
        pattern = re.escape(old_form) + r'(?![\w-]|[.:]\w)'
        text = re.sub(pattern, new_form.replace('\\', r'\\'), text, flags=re.IGNORECASE)
    return text
