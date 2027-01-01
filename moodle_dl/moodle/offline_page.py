"""Saved pages that open without a connection: nothing in them contacts a server before the student clicks a link."""

import html
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from html.parser import HTMLParser
from types import MappingProxyType
from urllib.parse import urljoin, urlsplit

from moodle_dl.moodle.former_addresses import FormerAddresses
from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.moodle.pluginfile import PluginFile, build_download_url, parse_pluginfile_url
from moodle_dl.types import MoodleURL

VOID_TAGS = frozenset(
    {'area', 'br', 'col', 'embed', 'hr', 'img', 'input', 'param', 'source', 'track', 'wbr', 'base', 'link', 'meta'}
)

# Removed with everything in them
_ACTIVE_TAGS = frozenset({'script', 'noscript', 'template', 'applet'})
# Only the tag is removed. What is inside stays.
_TAGS_OF_A_WEBSITE = frozenset(
    {'html', 'head', 'body', 'base', 'link', 'meta', 'form', 'frameset', 'noframes', 'param', 'plaintext', 'portal'}
)
_TAGS_WITH_A_WINDOW = {'iframe': 'src', 'frame': 'src', 'embed': 'src', 'object': 'data', 'fencedframe': 'src'}
_MEDIA_TAGS = frozenset({'audio', 'video'})
_TAGS_OF_LINKS = frozenset({'a', 'area'})
_ATTRIBUTES_THAT_SEND_SOMETHING = frozenset(
    {'srcset', 'imagesrcset', 'ping', 'action', 'formaction', 'background', 'lowsrc', 'dynsrc', 'srcdoc', 'manifest'}
)
_ADDRESSES_OF_LINKS = re.compile(r'(?:https?:|mailto:|tel:|#)', re.IGNORECASE)
# A backslash can hide the name of a function in CSS.
_CSS_WITH_ADDRESS = re.compile(r'url\s*\(|@import|image(?:-set)?\s*\(|src\s*\(|\\', re.IGNORECASE)
# For example `fill` and `mask`. A part of the same picture starts with "#".
_ADDRESS_IN_SVG = re.compile(r'url\s*\(\s*["\']?\s*(?![#\s"\'])', re.IGNORECASE)
_TEXT_ATTRIBUTES = frozenset({'alt', 'title', 'value', 'placeholder', 'label', 'aria-label', 'src', 'href'})

# A second barrier behind OfflineHtml, also for files of the Moodle that could not be downloaded
_CONTENT_SECURITY_POLICY = (
    "default-src 'none'; img-src 'self' file: data:; media-src 'self' file: data:; style-src 'unsafe-inline'; "
    "base-uri 'none'; form-action 'none'"
)

_STYLE = """
body { font-family: system-ui, sans-serif; line-height: 1.5; color: #1d2125; background: #fff; margin: 0 auto;
  max-width: 60rem; padding: 1rem; }
img, video { max-width: 100%; }
table { border-collapse: collapse; }
td, th { padding: 0.25rem 0.5rem; vertical-align: top; }
.accesshide, .sr-only, .visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden;
  clip-path: inset(50%); }
.d-none, .questionflag { display: none; }
.que, .answered-page { border: 1px solid #ced4da; border-radius: 0.5rem; margin: 0 0 1.5rem; padding: 1rem; }
.que .info { display: flex; flex-wrap: wrap; gap: 0 1.5rem; align-items: baseline; margin-bottom: 0.5rem; }
.que .info h3, .answered-page h3 { font-size: 1.1rem; margin: 0; }
.que .formulation { background: #e7f3f5; padding: 0.75rem; border-radius: 0.25rem; }
.que .outcome, .que .comment, .overall-feedback, .feedback-of-answer { background: #fcefdc; padding: 0.75rem;
  border-radius: 0.25rem; margin-top: 0.75rem; }
.que fieldset { border: 0; margin: 0; padding: 0; min-width: 0; }
.que .answer > div { padding: 0.25rem; }
.que .answer > div > input, .que .answer .d-flex { display: inline-flex; vertical-align: top; }
.que .specificfeedback { background: #fcefdc; padding: 0 0.25rem; }
.feedback-of-gap { display: inline-block; background: #fcefdc; padding: 0 0.25rem; margin: 0.125rem 0.25rem;
  vertical-align: top; }
.correct { background-color: #d1e7dd; }
.incorrect { background-color: #f8d7da; }
.partiallycorrect { background-color: #fff3cd; }
.que.correct, .que.incorrect, .que.partiallycorrect { background: none; }
.drop { border: 1px solid #6a737b; background: #fff; padding: 0 0.5rem; }
.draghome, .marker { display: inline-block; border: 1px solid #6a737b; background: #fff; padding: 0 0.5rem;
  margin: 0.125rem; }
.droparea { position: relative; display: inline-block; margin-bottom: 0.5rem; }
.droparea .dropbackground { max-width: none; }
.placed { position: absolute; background: #fff; border: 1px solid #1d2125; padding: 0 0.25rem; }
.placed-marker { position: absolute; white-space: nowrap; background: #ffffffd0; }
.placed-marker::before { content: "+"; position: absolute; left: -0.3em; top: -0.75em; font-weight: bold; }
.que .ddarea { overflow-x: auto; }
.fa-check::before, .fa-circle-check::before, .fa-check-circle::before { content: "\\2713"; }
.fa-xmark::before, .fa-circle-xmark::before, .fa-times::before, .fa-remove::before, .fa-times-circle::before {
  content: "\\2717"; }
.fa-check-square::before, .fa-circle-half-stroke::before { content: "\\25D0"; }
.text-success { color: #0f6b3d; }
.text-danger { color: #b3261e; }
"""


@dataclass(frozen=True)
class PageSite:
    "The Moodle that a page comes from. Its texts can still have an address from before a move."

    moodle_url: MoodleURL
    former_addresses: FormerAddresses


@dataclass
class OfflineHtml:
    "A part of a page that contacts no server by itself."

    html: str
    # Downloads with the token of all files of the Moodle that the part shows, and of those of the named components
    # that it links to. The address in the HTML is changed to the local copy later, see LocalLinks.
    file_urls: list[str] = field(default_factory=list)


def list_files(file_urls: list[str], listed_files: list[dict], folder: str, content_type: str) -> list[dict]:
    """
    @param listed_files: Files that Moodle lists itself, with their size and time
    @return: The other ones of these addresses, as entries of a module
    """
    known_files = {parse_pluginfile_url(file.get('fileurl', '')) for file in listed_files}
    result = []
    for file_url in file_urls:
        moodle_file = parse_pluginfile_url(file_url)
        name = moodle_file.path.rpartition('/')[2] if moodle_file is not None else ''
        if name and moodle_file not in known_files:
            known_files.add(moodle_file)
            result.append({'filename': name, 'filepath': folder, 'fileurl': file_url, 'type': content_type})
    return result


def build_page(title: str, body: str, language: str | None = None) -> str:
    "@param language: None if the page is in the language of the course, which is not known"
    lang = f' lang="{html.escape(language)}"' if language else ''
    return (
        f'<!DOCTYPE html>\n<html{lang}>\n<head>\n<meta charset="utf-8">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{_CONTENT_SECURITY_POLICY}">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<title>{html.escape(title)}</title>\n<style>{_STYLE}</style>\n</head>\n<body>\n{body}\n</body>\n</html>\n'
    )


def make_offline(
    text: str,
    site: PageSite,
    is_own_component: Callable[[str], bool],
    copies: Mapping[PluginFile, str] = MappingProxyType({}),
) -> OfflineHtml:
    """
    Remove scripts and forms. What another server would show becomes a link to it.
    @param is_own_component: Whether linked files of this component of Moodle belong to the page, like `mod_lesson`.
        Files that are shown always do.
    @param copies: The address of an equal file that the page shows in place of this one
    """
    parser = _OfflineParser(site, is_own_component, copies)
    # A browser ends this at the next ">", the parser hides everything after it or raises an error.
    parser.feed(text.replace('<![', '<!x'))
    parser.close()
    parser.finish()
    return OfflineHtml(''.join(parser.result), list(dict.fromkeys(parser.file_urls)))


class _OfflineParser(HTMLParser):
    def __init__(self, site: PageSite, is_own_component: Callable[[str], bool], copies: Mapping[PluginFile, str]):
        super().__init__(convert_charrefs=False)
        self.result: list[str] = []
        self.file_urls: list[str] = []
        self._moodle_url = site.moodle_url
        self._former_addresses = site.former_addresses
        self._is_own_component = is_own_component
        self._copies = copies
        self._active_tag: str | None = None
        self._active_depth = 0
        self._style: list[str] | None = None
        self._is_in_window = False  # In an iframe
        self._media_tag: str | None = None
        self._links_after_media: list[str] = []

    def finish(self) -> None:
        "Call it after close(), because Moodle can send HTML whose last tags are not closed."
        self._end_style()
        self._end_media()

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        # In HTML the slash means nothing, except in pictures of SVG and formulas.
        if tag not in VOID_TAGS and tag in (_ACTIVE_TAGS | _MEDIA_TAGS | {'style', 'iframe'}):
            self.handle_endtag(tag)

    def handle_starttag(self, tag, attrs):
        if self._active_tag is not None:
            self._active_depth += tag == self._active_tag
            return
        if self._is_in_window:
            return
        if tag in _ACTIVE_TAGS:
            self._active_tag, self._active_depth = tag, 1
            return
        if tag in _TAGS_OF_A_WEBSITE:
            return
        if tag == 'style':
            self._style = []
            return
        attributes = {name.lower(): value or '' for name, value in reversed(attrs)}
        if tag in _TAGS_WITH_A_WINDOW:
            self._is_in_window = tag == 'iframe'
            address = attributes.get(_TAGS_WITH_A_WINDOW[tag], '')
            self._keep_shown_file(address)
            self._add_link(address, attributes.get('title', ''))
            return
        if tag == 'input' and attributes.get('type', '').strip().lower() == 'hidden':
            return
        self._add_tag(tag, attributes, self.get_starttag_text() or '')

    def handle_endtag(self, tag):
        if self._active_tag is not None:
            self._active_depth -= tag == self._active_tag
            if self._active_depth == 0:
                self._active_tag = None
            return
        if tag == 'iframe':
            self._is_in_window = False
        elif self._is_in_window:
            return
        elif tag == 'style':
            self._end_style()
        elif tag not in _TAGS_OF_A_WEBSITE and tag not in _TAGS_WITH_A_WINDOW:
            self.result.append(f'</{tag}>')
            if tag == self._media_tag:
                self._end_media()

    def handle_data(self, data):
        if self._style is not None:
            self._style.append(data)
        else:
            self._add_text(data.replace('<', '&lt;'))

    def handle_entityref(self, name):
        self._add_text(f'&{name};')

    def handle_charref(self, name):
        self._add_text(f'&#{name};')

    def _add_text(self, text: str) -> None:
        if self._active_tag is None and not self._is_in_window:
            self.result.append(text)

    def _end_style(self) -> None:
        css = ''.join(self._style or [])
        self._style = None
        if css and '<' not in css and not _CSS_WITH_ADDRESS.search(css):
            self.result.append(f'<style>{css}</style>')

    def _end_media(self) -> None:
        self.result += self._links_after_media
        self._media_tag, self._links_after_media = None, []

    def _add_tag(self, tag: str, attributes: dict[str, str], source: str) -> None:
        kept = {}
        for name, value in attributes.items():
            if name.startswith('on') or name in _ATTRIBUTES_THAT_SEND_SOMETHING:
                continue
            if name == 'style' and _CSS_WITH_ADDRESS.search(value):
                continue
            if name not in _TEXT_ATTRIBUTES and _ADDRESS_IN_SVG.search(value):
                continue
            if name in ('href', 'xlink:href'):
                if tag in _TAGS_OF_LINKS:
                    value = self._keep_link(value)
                elif not value.strip().startswith('#'):
                    value = None
            elif name in ('src', 'poster', 'data', 'code', 'codebase', 'classid', 'archive'):
                value = self._keep_shown_file(value)
            if value is not None:
                kept[name] = value

        left_out = attributes.get('src', '') if 'src' not in kept else ''
        if tag in _MEDIA_TAGS:
            self._end_media()
            self._media_tag = tag
        if left_out and (tag in ('source', 'track') or tag in _MEDIA_TAGS):
            self._links_after_media.append(self._build_link(left_out, ''))
        elif left_out:
            # A picture, or a button with a picture
            self._add_link(left_out, attributes.get('alt', ''))
        if left_out and tag not in _MEDIA_TAGS:
            return
        if kept == attributes:
            self.result.append(source)
            return
        end = '/>' if source.endswith('/>') else '>'
        self.result.append(f'<{tag}{"".join(f" {name}={_quote(value)}" for name, value in kept.items())}{end}')

    def _keep_link(self, address: str) -> str | None:
        file_url = self._find_file(address)
        if file_url is not None and self._is_own_component(_component_of(file_url)):
            self.file_urls.append(file_url)
        address = self._to_absolute(address)
        return address if _ADDRESSES_OF_LINKS.match(address) else None

    def _keep_shown_file(self, address: str) -> str | None:
        "@return: None for everything that is neither a file of the Moodle nor in the page itself"
        if re.match(r'\s*data:', address, re.IGNORECASE):
            return address
        file_url = self._find_file(address)
        if file_url is None:
            return None
        copy_url = self._copies.get(parse_pluginfile_url(file_url))
        self.file_urls.append(copy_url or file_url)
        return copy_url or self._to_absolute(address)

    def _find_file(self, address: str) -> str | None:
        return build_download_url(self._moodle_url, self._to_absolute(address))

    def _to_absolute(self, address: str) -> str:
        address = address.strip()
        if address.startswith('#'):
            return address
        try:
            absolute_address = urljoin(self._moodle_url.url_for_links, address)
        except ValueError:
            return ''
        return self._former_addresses.to_present_address(absolute_address)

    def _add_link(self, address: str, name: str) -> None:
        self.result.append(self._build_link(address, name))

    def _build_link(self, address: str, name: str) -> str:
        address = self._to_absolute(address)
        path_on_moodle = find_path_on_moodle(address, self._moodle_url) or ''
        if path_on_moodle.startswith(('theme/image.php', 'pix/')) or not re.match(r'https?://', address, re.IGNORECASE):
            return html.escape(name)
        link = self._keep_link(address)
        return f'<a href={_quote(link or "")}>{html.escape(name or _name_of_target(address))}</a>'


def _quote(value: str) -> str:
    return f'"{html.escape(value)}"'


def _component_of(file_url: str) -> str:
    return parse_pluginfile_url(file_url).path.split('/')[1]


def _name_of_target(address: str) -> str:
    parts = urlsplit(address)
    return f'{parts.hostname or ""}{parts.path}'
