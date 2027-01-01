"""What a browser would load when it opens a saved page."""

import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from tests.fake_moodle import FakeMoodle

_FIXTURES = Path(__file__).parent / 'fixtures' / 'reviews'
_LINKS = {('a', 'href'), ('area', 'href')}
_ADDRESSES = {
    *('src', 'href', 'srcset', 'poster', 'data', 'background', 'action', 'formaction', 'ping', 'xlink:href'),
    *('srcdoc', 'imagesrcset', 'codebase', 'archive', 'manifest', 'style', 'content', 'fill', 'mask', 'filter'),
}


class _Loads(HTMLParser):
    def __init__(self):
        super().__init__()
        self.addresses: list[str] = []
        self.tags: set[str] = set()
        self._is_in_style = False

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        self._is_in_style = tag == 'style'
        for name, value in attrs:
            if name in _ADDRESSES and (tag, name) not in _LINKS and value:
                is_text = name in ('content', 'style', 'fill', 'mask', 'filter')
                self.addresses += re.findall(r'url\(\s*([^)]*)\)', value) if is_text else [value]

    def handle_endtag(self, tag):
        self._is_in_style = False

    def handle_data(self, data):
        if self._is_in_style:
            self.addresses += re.findall(r'url\(|@import', data)


def find_loaded_addresses(text: str) -> list[str]:
    "Everything but links, which wait for a click. Scripts could load anything, so a page must have none."
    parser = _Loads()
    parser.feed(text)
    parser.close()
    assert parser.tags.isdisjoint({'script', 'iframe', 'object', 'embed', 'form', 'link', 'base'})
    return parser.addresses


def assert_shows_everything_offline(page: Path) -> None:
    for address in find_loaded_addresses(page.read_text(encoding='utf-8')):
        assert address.startswith(('data:', '#')) or (page.parent / unquote(address)).is_file(), address


def load_recorded(name: str, site: FakeMoodle):
    "An answer of Moodle 4.5.17 about the seeded data of tools/moodle-instance. Its files exist on the fake site."
    text = (_FIXTURES / f'{name}.json').read_text(encoding='utf-8')
    for path in set(re.findall(r'http://moodle\.invalid/pluginfile\.php/([^"\\&]+)', text)):
        site.add_file(path, f'content of {path}'.encode(), 'image/png')
    return json.loads(text.replace('http://moodle.invalid/', site.base_url))
