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
# Only they may show something from another website.
_MEDIA = {
    *(('img', 'src'), ('input', 'src'), ('audio', 'src'), ('video', 'src'), ('video', 'poster'), ('source', 'src')),
    *(('image', 'href'), ('image', 'src'), ('feimage', 'href')),
}


class _Loads(HTMLParser):
    def __init__(self):
        super().__init__()
        self.addresses: list[str] = []
        self.media_of_websites: list[str] = []
        self.tags: set[str] = set()
        self._is_in_style = False

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        self._is_in_style = tag == 'style'
        for name, value in attrs:
            if (tag, name) in _MEDIA and re.match('https?://', value or ''):
                self.media_of_websites.append(value)
            elif name in _ADDRESSES and (tag, name) not in _LINKS and value:
                is_text = name in ('content', 'style', 'fill', 'mask', 'filter')
                self.addresses += re.findall(r'url\(\s*([^)]*)\)', value) if is_text else [value]

    def handle_endtag(self, tag):
        self._is_in_style = False

    def handle_data(self, data):
        if self._is_in_style:
            self.addresses += [address or '@import' for address in re.findall(r'url\(\s*([^)]*)|@import', data)]


# Everything that a page of make_offline() and build_page() can have. What loads or runs something does not belong here.
_HARMLESS_TAGS = set(
    'html head meta title style body a abbr area audio b br button caption center cite code col colgroup div dd dl em'
    ' dt fieldset figure filter foreignobject h1 h2 h3 h4 h5 h6 hr i img input label legend li map math mi mn mo mrow'
    ' mfrac mtext ol optgroup option p picture pre select source small span strong sub sup svg switch g path rect'
    ' circle image feimage text use table tbody td textarea tfoot th thead tr track u ul video'.split()
)
# A tag as OfflineHtml writes it, so that no browser can read it in another way
_WRITTEN_TAG = re.compile(r'<(?:/[a-z][a-z0-9]*|[a-z][a-z0-9]*(?: [a-z][a-z0-9:-]*="[^"<>]*")*)>')
_HEADERS_OF_PAGE = ('Content-Security-Policy', 'x-dns-prefetch-control')


def assert_every_browser_finds_the_same_tags(body: str) -> None:
    """
    Looks at the text and not at the result of a parser, because parsers and browsers differ: each "<" begins a tag in
    the one form that we write, and nowhere is another one.
    """
    rest = _WRITTEN_TAG.sub('', body)
    assert '<' not in rest, rest
    tags = set(re.findall(r'</?([a-z0-9]+)', body))
    assert tags <= _HARMLESS_TAGS - {'html', 'head', 'meta', 'title', 'body'}, tags
    for style in re.findall(r'<style>(.*?)</style>', body, re.DOTALL):
        assert '&' not in style


def find_loaded_addresses(text: str) -> tuple[list[str], list[str]]:
    """
    Everything but links, which wait for a click. Scripts could load anything, so a page must have none.
    @return: The pictures, sounds and videos that have the address of a server, and everything else
    """
    assert re.findall(r'<meta\s[^>]*http-equiv\W*([\w-]+)', text) in ([], list(_HEADERS_OF_PAGE))
    parser = _Loads()
    parser.feed(text)
    parser.close()
    assert parser.tags <= _HARMLESS_TAGS, parser.tags - _HARMLESS_TAGS
    return parser.media_of_websites, parser.addresses


def assert_shows_everything_offline(page: Path) -> None:
    assert_every_browser_finds_the_same_tags(
        page.read_text(encoding='utf-8').partition('<body>')[2].partition('</body>')[0]
    )
    media_of_websites, addresses = find_loaded_addresses(page.read_text(encoding='utf-8'))
    assert media_of_websites == []
    for address in addresses:
        assert address.startswith(('data:', '#')) or (page.parent / unquote(address)).is_file(), address


def load_recorded(name: str, site: FakeMoodle):
    "An answer of Moodle 4.5.17 about the seeded data of tools/moodle-instance. Its files exist on the fake site."
    text = (_FIXTURES / f'{name}.json').read_text(encoding='utf-8')
    for path in set(re.findall(r'http://moodle\.invalid/pluginfile\.php/([^"\\&]+)', text)):
        site.add_file(path, f'content of {path}'.encode(), 'image/png')
    return json.loads(text.replace('http://moodle.invalid/', site.base_url))
