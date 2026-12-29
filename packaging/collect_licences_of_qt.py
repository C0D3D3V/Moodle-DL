"""
Writes the licence texts of the foreign code in Qt and Chromium into licences_of_qt.txt.xz. The packages of PySide6
do not have them. Run it again after an update of PySide6, because build.py refuses the texts of another version:

    uv run python packaging/collect_licences_of_qt.py
"""

import importlib.metadata
import lzma
import re
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests
from sources import LICENCES_OF_QT

SITE = 'https://doc.qt.io/qt-6/'
LISTS = {
    'licenses-used-in-qt.html': re.compile(r'href="([\w.-]+-attribution-[\w.-]+\.html)"'),
    'qtwebengine-licensing.html': re.compile(r'href="(qtwebengine-3rdparty-[\w.-]+\.html)"'),
}
FEWEST_PAGES = 100
# It stands below every page and belongs to the documentation.
NOTICE_OF_THE_SITE = re.compile(r'\s*\u00a9 \d+ The Qt Company Ltd\.\s+Documentation contributions.*', re.DOTALL)
BLOCKS = {'p', 'pre', 'h1', 'h2', 'h3', 'li', 'tr', 'div', 'br'}


class _Text(HTMLParser):
    "The text inside of <article>"

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._is_inside = False

    def handle_starttag(self, tag, attrs) -> None:
        if tag == 'article':
            self._is_inside = True
        elif tag in BLOCKS:
            self.handle_data('\n')

    def handle_endtag(self, tag) -> None:
        if tag == 'article':
            self._is_inside = False
        elif tag in BLOCKS:
            self.handle_data('\n')

    def handle_data(self, data) -> None:
        if self._is_inside:
            self.parts.append(data)


def main() -> None:
    version = importlib.metadata.version('PySide6')
    pages = []
    for name, links in LISTS.items():
        text = _fetch(name)
        if f'Qt {version.rpartition(".")[0]}' not in text and name == 'licenses-used-in-qt.html':
            raise SystemExit(f'{SITE} does not describe Qt {version}')
        found = sorted(set(links.findall(text)))
        if len(found) < FEWEST_PAGES:
            raise SystemExit(f'{name} has only {len(found)} links')
        pages += found
    with ThreadPoolExecutor(4) as pool:
        texts = list(pool.map(_text_of_page, pages))
    LICENCES_OF_QT.write_bytes(lzma.compress((f'Qt {version}\n\n' + '\n\n'.join(texts) + '\n').encode(), preset=9))
    print(f'{LICENCES_OF_QT}: {len(pages)} parts')


def _fetch(page: str) -> str:
    response = requests.get(urljoin(SITE, page), timeout=60)
    response.raise_for_status()
    response.encoding = 'utf-8'
    return response.text


def _text_of_page(page: str) -> str:
    parser = _Text()
    parser.feed(_fetch(page))
    text = re.sub(r'\n\s*\n\s*', '\n\n', NOTICE_OF_THE_SITE.sub('', ''.join(parser.parts))).strip()
    if len(text) < 100:
        raise SystemExit(f'{page} has no licence text')
    return f'{"=" * 80}\n{text}'


if __name__ == '__main__':
    main()
