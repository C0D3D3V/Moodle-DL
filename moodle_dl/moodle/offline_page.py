"""Saved pages that open without a connection: nothing in them contacts a server before the student clicks a link."""

import html
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from html.parser import HTMLParser
from types import MappingProxyType
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from moodle_dl.moodle.former_addresses import FormerAddresses
from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.moodle.pluginfile import PluginFile, build_download_url, parse_pluginfile_url
from moodle_dl.types import MoodleURL

VOID_TAGS = frozenset(
    {'area', 'br', 'col', 'embed', 'hr', 'img', 'input', 'param', 'source', 'track', 'wbr', 'base', 'link', 'meta'}
)

# Removed with everything in them. A browser shows nothing of it either.
_HIDDEN_TAGS = frozenset({'script', 'template', 'noembed', 'noframes'})
_TAGS_WITH_A_WINDOW = {'iframe': 'src', 'frame': 'src', 'embed': 'src', 'object': 'data', 'fencedframe': 'src'}
_MEDIA_TAGS = frozenset({'audio', 'video'})
_TAGS_OF_LINKS = frozenset({'a', 'area'})

_SVG_TAGS = frozenset(
    'svg g path rect circle ellipse line polyline polygon text tspan textpath defs clippath mask pattern symbol use'
    ' lineargradient radialgradient stop marker image desc filter feblend fecolormatrix fecomposite fedropshadow'
    ' feflood fegaussianblur femerge femergenode feoffset'.split()
)
_MATHML_TAGS = frozenset(
    'math mi mn mo ms mtext mspace mrow mfrac msqrt mroot mstyle merror mpadded mphantom mfenced menclose msub msup'
    ' msubsup munder mover munderover mmultiscripts mprescripts none mtable mtr mtd semantics annotation'.split()
)
# Of every other tag only the content stays. A tag whose content a browser does not read as HTML must not come in here:
# `textarea` and `style` have rules of their own.
_ALLOWED_TAGS = (
    frozenset(
        'a abbr acronym address area article aside audio b bdi bdo big blockquote br button caption center cite code'
        ' col colgroup dd del details dfn dir div dl dt em fieldset figcaption figure font footer h1 h2 h3 h4 h5 h6'
        ' header hr i img input ins kbd label legend li main map mark menu meter nav nobr ol optgroup option output p'
        ' picture pre progress q rp rt ruby s samp section select small source span strike strong sub summary sup'
        ' table tbody td textarea tfoot th thead time tr track tt u ul var video wbr'.split()
    )
    | _SVG_TAGS
    | _MATHML_TAGS
)

# A browser does so only in pictures of SVG and formulas. The others would hide everything that follows.
_TAGS_THAT_A_SLASH_ENDS = (
    _SVG_TAGS | _MATHML_TAGS | _HIDDEN_TAGS | _MEDIA_TAGS | {'style', 'iframe', 'object', 'textarea'}
)

# No browser reads an address in them.
_PLAIN_ATTRIBUTES = frozenset(
    'abbr align alt bgcolor border cellpadding cellspacing char charoff checked class color cols colspan controls'
    ' coords datetime dir disabled face for frame headers height hidden high hspace id kind label lang loop low max'
    ' maxlength min multiple muted noshade nowrap open optimum placeholder readonly reversed role rows rowspan rules'
    ' scope selected shape size span srclang start step tabindex title translate type usemap valign value vspace width'
    ' wrap'
    # SVG
    ' clippathunits cx cy d dx dy fr fx fy gradientunits in in2 k1 k2 k3 k4 lengthadjust markerheight markerunits'
    ' markerwidth maskcontentunits maskunits mode offset operator orient pathlength patterncontentunits patternunits'
    ' points preserveaspectratio r refx refy result rotate rx ry spreadmethod startoffset stddeviation textlength'
    ' values version viewbox x x1 x2 xmlns xmlns:xlink xml:space y y1 y2'
    # MathML
    ' accent accentunder close columnalign columnlines columnspacing columnspan depth displaystyle encoding fence form'
    ' largeop linethickness lspace mathbackground mathcolor mathsize mathvariant maxsize minsize movablelimits'
    ' notation rowalign rowlines rowspacing rspace scriptlevel separator separators stretchy symmetric'
    ' voffset'.split()
)
# They can hold `url()`. Most are attributes of SVG, which a browser reads like CSS.
_CSS_ATTRIBUTES = frozenset(
    'style alignment-baseline baseline-shift clip-path clip-rule color-interpolation-filters display'
    ' dominant-baseline fill fill-opacity fill-rule filter flood-color flood-opacity font-family font-size font-style'
    ' font-weight gradienttransform letter-spacing marker-end marker-mid marker-start mask opacity overflow paint-order'
    ' patterntransform stop-color stop-opacity stroke stroke-dasharray stroke-dashoffset stroke-linecap'
    ' stroke-linejoin stroke-miterlimit stroke-opacity stroke-width text-anchor text-decoration transform'
    ' vector-effect visibility word-spacing writing-mode'.split()
)
_LINK_ATTRIBUTES = frozenset({'href', 'xlink:href'})
_ATTRIBUTES_WITH_A_SHOWN_FILE = frozenset({'src', 'poster'})

_ADDRESSES_OF_LINKS = re.compile(r'(?:https?:|mailto:|tel:|#)', re.IGNORECASE)
_MEDIA_IN_THE_PAGE = re.compile(r'\s*data:(?:image|audio|video)/', re.IGNORECASE)

_CSS_FUNCTIONS = frozenset(
    'rgb rgba hsl hsla hwb lab lch oklab oklch color-mix calc min max clamp var attr counter counters'
    ' matrix matrix3d translate translatex translatey translatez translate3d rotate rotatex rotatey rotatez rotate3d'
    ' scale scalex scaley scalez scale3d skew skewx skewy perspective'
    ' linear-gradient radial-gradient conic-gradient repeating-linear-gradient repeating-radial-gradient'
    ' repeating-conic-gradient cubic-bezier steps repeat minmax fit-content polygon circle ellipse inset path'
    ' blur brightness contrast drop-shadow grayscale hue-rotate invert opacity saturate sepia'
    ' not is where has nth-child nth-last-child nth-of-type nth-last-of-type lang dir'.split()
)
_CSS_FUNCTION = re.compile(r'(?<![\w-])([\w-]*)\(')
_CSS_ADDRESS_IN_THE_PAGE = re.compile(r'url\(\s*["\']?#[\w.:-]*["\']?\s*\)', re.IGNORECASE)
# A backslash can hide the name of a function.
_UNSAFE_IN_CSS = re.compile(r'[\\\0]|@(?!media\b|supports\b|keyframes\b)', re.IGNORECASE)

# For example `sesskey`, `wstoken` and the `key` of a login without a password
_NAME_OF_A_SECRET = re.compile(r'\w*(?:token|key|password)', re.IGNORECASE)
_SECRET_IN_PATH = re.compile(r'(?P<script>/tokenpluginfile\.php|/rss/file\.php/\d+)/[^/]*', re.IGNORECASE)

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
        # Otherwise a browser can look up the servers of links before a click.
        '<meta http-equiv="x-dns-prefetch-control" content="off">\n'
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
    Keep only tags, attributes and addresses that are known to be harmless. What another server would show becomes a
    link to it. Everything is written anew from what the parser understood, and "<" is encoded everywhere else, so a
    browser that reads the source in another way than the parser finds no other tags.
    @param is_own_component: Whether linked files of this component of Moodle belong to the page, like `mod_lesson`.
        Files that are shown always do.
    @param copies: The address of an equal file that the page shows in place of this one
    """
    parser = _OfflineParser(_Addresses(site, is_own_component, copies))
    # A browser ends this at the next ">", the parser hides everything after it or raises an error.
    parser.feed(text.replace('<![', '<!x'))
    parser.close()
    parser.finish()
    return OfflineHtml(''.join(parser.result), list(dict.fromkeys(parser.file_urls)))


@dataclass(frozen=True)
class _Target:
    # As the page has it
    address: str
    # The download with the token, if the file belongs to the page
    file_url: str | None = None


class _Addresses:
    def __init__(self, site: PageSite, is_own_component: Callable[[str], bool], copies: Mapping[PluginFile, str]):
        self._moodle_url = site.moodle_url
        self._former_addresses = site.former_addresses
        self._is_own_component = is_own_component
        self._copies = copies

    def find_link_target(self, address: str) -> _Target | None:
        "@return: None for everything that a link must not open, for example a script or a file of the computer"
        address = self._to_absolute(address)
        file_url = self._find_file(address)
        if file_url is not None:
            fragment = address.partition('#')[2]
            written = self._for_browser(file_url) + (f'#{fragment}' if fragment else '')
            is_of_page = self._is_own_component(_component_of(file_url))
            return _Target(written, file_url if is_of_page else None)
        return _Target(self._without_secrets(address)) if _ADDRESSES_OF_LINKS.match(address) else None

    def find_shown_file(self, address: str) -> _Target | None:
        "@return: None for everything that is neither a file of the Moodle nor in the page itself"
        if _MEDIA_IN_THE_PAGE.match(address):
            return _Target(address.strip())
        file_url = self._find_file(self._to_absolute(address))
        if file_url is None:
            return None
        copy_url = self._copies.get(parse_pluginfile_url(file_url))
        file_url = (copy_url and self._find_file(copy_url)) or file_url
        return _Target(self._for_browser(file_url), file_url)

    def is_sign_of_moodle(self, address: str) -> bool:
        "Like the flag of a question. It is no content."
        path_on_moodle = find_path_on_moodle(self._to_absolute(address), self._moodle_url) or ''
        return path_on_moodle.startswith(('theme/image.php', 'pix/'))

    def _find_file(self, address: str) -> str | None:
        return build_download_url(self._moodle_url, address)

    def _for_browser(self, file_url: str) -> str:
        "Written from the address of the Moodle, because the one in the text can have a key or another scheme."
        site = self._moodle_url.url_for_links
        return f'{site}pluginfile.php{file_url.removeprefix(f"{site}webservice/pluginfile.php")}'

    def _to_absolute(self, address: str) -> str:
        address = address.strip()
        if address == '' or address.startswith('#'):
            return address
        try:
            absolute_address = urljoin(self._moodle_url.url_for_links, address)
        except ValueError:
            return ''
        return self._former_addresses.to_present_address(absolute_address)

    def _without_secrets(self, address: str) -> str:
        if find_path_on_moodle(address, self._moodle_url) is None:
            return address
        parts = urlsplit(address)
        query = '&'.join(
            part
            for part in parts.query.split('&')
            if not _NAME_OF_A_SECRET.fullmatch(unquote(part.partition('=')[0]).strip())
        )
        path = _SECRET_IN_PATH.sub(r'\g<script>', parts.path)
        return urlunsplit((parts.scheme, parts.netloc.rpartition('@')[2], path, query, parts.fragment))


class _OfflineParser(HTMLParser):
    def __init__(self, addresses: _Addresses):
        super().__init__(convert_charrefs=True)
        self.result: list[str] = []
        self.file_urls: list[str] = []
        self._addresses = addresses
        self._hidden_tag: str | None = None
        self._hidden_depth = 0
        self._style: list[str] | None = None
        self._is_in_textarea = False
        self._is_in_window = False  # In an iframe
        self._media_tag: str | None = None
        self._links_after_media: list[str] = []
        # Of each open <object>: where its content starts in the result, its address and the link to it
        self._objects: list[tuple[int, str, str]] = []

    def finish(self) -> None:
        "Call it after close(), because Moodle can send HTML whose last tags are not closed."
        self._end_style()
        self._end_textarea()
        self._end_media()
        while self._objects:
            self._end_object()

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in _TAGS_THAT_A_SLASH_ENDS:
            self.handle_endtag(tag)

    def handle_starttag(self, tag, attrs):
        if self._hidden_tag is not None:
            self._hidden_depth += tag == self._hidden_tag
            return
        if self._is_in_window:
            return
        if self._is_in_textarea:
            # Older versions of Python find tags in it, a browser shows their source.
            self._add_text(self.get_starttag_text() or '')
            return
        if tag in _HIDDEN_TAGS:
            self._hidden_tag, self._hidden_depth = tag, 1
            return
        if tag == 'style':
            self._style = []
            return
        attributes: dict[str, str] = {}
        for name, value in attrs:
            attributes.setdefault(name, value or '')
        if tag in _TAGS_WITH_A_WINDOW:
            self._is_in_window = tag == 'iframe'
            self._add_link_to_window(tag, attributes)
        elif tag in _ALLOWED_TAGS and not _is_secret_field(tag, attributes):
            self._is_in_textarea = tag == 'textarea'
            self._add_tag(tag, attributes)

    def handle_endtag(self, tag):
        if self._hidden_tag is not None:
            self._hidden_depth -= tag == self._hidden_tag
            if self._hidden_depth == 0:
                self._hidden_tag = None
        elif tag == 'iframe':
            self._is_in_window = False
        elif self._is_in_window:
            return
        elif tag == 'textarea':
            self._end_textarea()
        elif self._is_in_textarea:
            self._add_text(f'</{tag}>')
        elif tag == 'style':
            self._end_style()
        elif tag == 'object':
            if self._objects:
                self._end_object()
        elif tag in _ALLOWED_TAGS and tag not in VOID_TAGS:
            self.result.append(f'</{tag}>')
            if tag == self._media_tag:
                self._end_media()

    def handle_data(self, data):
        if self._style is not None:
            self._style.append(data)
        elif self._hidden_tag is None and not self._is_in_window:
            self._add_text(data)

    def _add_text(self, text: str) -> None:
        self.result.append(html.escape(text, quote=False))

    def _end_style(self) -> None:
        css = ''.join(self._style or [])
        self._style = None
        # In SVG a browser finds entities and tags in it.
        if css and _loads_nothing(css) and not re.search('[<&]', css):
            self.result.append(f'<style>{css}</style>')

    def _end_textarea(self) -> None:
        if self._is_in_textarea:
            self._is_in_textarea = False
            self.result.append('</textarea>')

    def _end_media(self) -> None:
        self.result += self._links_after_media
        self._media_tag, self._links_after_media = None, []

    def _end_object(self) -> None:
        start, address, link = self._objects.pop()
        # Often the content is a link to the same file, for browsers that can not show it.
        if address == '' or _quote(address) not in ''.join(self.result[start:]):
            self.result.insert(start, link)

    def _add_tag(self, tag: str, attributes: dict[str, str]) -> None:
        if tag == 'img' and not attributes.get('src'):
            attributes['src'] = attributes.get('srcset', '').strip().partition(' ')[0].rstrip(',')
        kept = self._select_attributes(tag, attributes)
        left_out = attributes.get('src', '') if 'src' not in kept else ''
        if tag in _MEDIA_TAGS:
            self._end_media()
            self._media_tag = tag
        if left_out and (tag in ('source', 'track') or tag in _MEDIA_TAGS):
            self._links_after_media.append(self._build_link(left_out, ''))
        elif left_out:
            # A picture, or a button with a picture
            self.result.append(self._build_link(left_out, attributes.get('alt', '')))
        if 'src' not in kept and (left_out or tag in ('source', 'track')) and tag not in _MEDIA_TAGS:
            return
        self.result.append(f'<{tag}{"".join(f" {name}={_quote(value)}" for name, value in kept.items())}>')

    def _select_attributes(self, tag: str, attributes: dict[str, str]) -> dict[str, str]:
        "@return: Those that may stay, with the addresses for the page. The files behind them are listed."
        kept = {}
        for name, value in attributes.items():
            if name in _PLAIN_ATTRIBUTES or name.startswith('aria-'):
                kept[name] = value
            elif name == 'name' and tag in ('a', 'map'):
                kept[name] = value
            elif name in _CSS_ATTRIBUTES:
                if _loads_nothing(value):
                    kept[name] = value
            elif name in _LINK_ATTRIBUTES or name in _ATTRIBUTES_WITH_A_SHOWN_FILE:
                target = self._find_target(tag, name, value)
                if target is not None:
                    self._list_file_of(target)
                    kept[name] = target.address
        return kept

    def _find_target(self, tag: str, attribute: str, address: str) -> _Target | None:
        if attribute in _ATTRIBUTES_WITH_A_SHOWN_FILE:
            return self._addresses.find_shown_file(address)
        if tag in _TAGS_OF_LINKS:
            return self._addresses.find_link_target(address)
        # In SVG, for example a shape that is used again
        is_in_page = address.strip().startswith('#') or (tag == 'image' and _MEDIA_IN_THE_PAGE.match(address))
        return _Target(address.strip()) if is_in_page else None

    def _list_file_of(self, target: _Target) -> None:
        if target.file_url is not None:
            self.file_urls.append(target.file_url)

    def _add_link_to_window(self, tag: str, attributes: dict[str, str]) -> None:
        address = attributes.get(_TAGS_WITH_A_WINDOW[tag], '')
        shown_file = self._addresses.find_shown_file(address)
        if shown_file is not None:
            self._list_file_of(shown_file)
            address = shown_file.address
        link = self._build_link(address, attributes.get('title', ''))
        if tag == 'object':
            target = self._addresses.find_link_target(address)
            self._objects.append((len(self.result), target.address if target is not None else '', link))
        else:
            self.result.append(link)

    def _build_link(self, address: str, name: str) -> str:
        "The link to something that the page does not show. Its file is listed."
        target = self._addresses.find_link_target(address)
        is_on_a_server = target is not None and re.match(r'https?://', target.address, re.IGNORECASE)
        if not is_on_a_server or self._addresses.is_sign_of_moodle(address):
            return html.escape(name)
        self._list_file_of(target)
        return f'<a href={_quote(target.address)}>{html.escape(name or _name_of_target(target.address))}</a>'


def _loads_nothing(css: str) -> bool:
    "Whether it has only functions that are known to need no address. Everything else can be a new way to load a file."
    css = _CSS_ADDRESS_IN_THE_PAGE.sub(' ', css)
    return not _UNSAFE_IN_CSS.search(css) and all(
        name == '' or name.lower() in _CSS_FUNCTIONS for name in _CSS_FUNCTION.findall(css)
    )


def _is_secret_field(tag: str, attributes: dict[str, str]) -> bool:
    "Hidden fields and the key of the session, which Moodle puts into forms"
    if tag not in ('input', 'button', 'textarea', 'output'):
        return False
    is_hidden = attributes.get('type', '').strip().lower() == 'hidden'
    return is_hidden or _NAME_OF_A_SECRET.fullmatch(attributes.get('name', '').strip()) is not None


def _quote(value: str) -> str:
    return f'"{html.escape(value)}"'


def _component_of(file_url: str) -> str:
    return parse_pluginfile_url(file_url).path.split('/')[1]


def _name_of_target(address: str) -> str:
    parts = urlsplit(address)
    return f'{parts.hostname or ""}{parts.path}'
