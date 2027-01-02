"""
Saved pages that open without a connection. By themselves they contact a server only for pictures, sounds and videos
that are not on the disk, and never for a script, a style, a font, a form or a frame.
"""

import html
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from html.parser import HTMLParser
from types import MappingProxyType
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from moodle_dl.moodle.former_addresses import FormerAddresses
from moodle_dl.moodle.offline_css import select_declarations, select_rules
from moodle_dl.moodle.page_guard import find_path_on_moodle
from moodle_dl.moodle.pluginfile import PluginFile, build_download_url, parse_pluginfile_url
from moodle_dl.moodle.unfinished_html import end_unfinished_markup
from moodle_dl.types import MoodleURL

VOID_TAGS = frozenset(
    {'area', 'br', 'col', 'embed', 'hr', 'img', 'input', 'param', 'source', 'track', 'wbr', 'base', 'link', 'meta'}
)

# Removed with everything in them. A browser shows nothing of it either.
_HIDDEN_TAGS = frozenset({'script', 'template', 'noembed', 'noframes', 'annotation-xml'})
# Each with the attribute that has the address
TAGS_WITH_A_WINDOW = {'iframe': 'src', 'frame': 'src', 'embed': 'src', 'object': 'data', 'fencedframe': 'src'}
_MEDIA_TAGS = frozenset({'audio', 'video'})
_TAGS_OF_LINKS = frozenset({'a', 'area'})
_CELLS = frozenset({'td', 'th'})

_SVG_TAGS = frozenset(
    'svg g path rect circle ellipse line polyline polygon text tspan textpath defs clippath mask pattern symbol use'
    ' lineargradient radialgradient stop marker image desc filter feblend fecolormatrix fecomposite fedropshadow'
    ' feflood fegaussianblur feimage femerge femergenode feoffset foreignobject switch'.split()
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
    _SVG_TAGS | _MATHML_TAGS | _HIDDEN_TAGS | _MEDIA_TAGS | {'style', 'iframe', 'object', 'textarea', 'title'}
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
    ' points preserveaspectratio r refx refy requiredextensions requiredfeatures result rotate rx ry spreadmethod'
    ' startoffset stddeviation systemlanguage textlength'
    ' values version viewbox x x1 x2 xmlns xmlns:xlink xml:space y y1 y2'
    # MathML
    ' accent accentunder close columnalign columnlines columnspacing columnspan depth displaystyle encoding fence form'
    ' largeop linethickness lspace mathbackground mathcolor mathsize mathvariant maxsize minsize movablelimits'
    ' notation rowalign rowlines rowspacing rspace scriptlevel separator separators stretchy symmetric'
    ' voffset'.split()
)
# They can hold `url()`. A browser reads these attributes of SVG like CSS.
_CSS_ATTRIBUTES = frozenset(
    'alignment-baseline baseline-shift clip-path clip-rule color-interpolation-filters display'
    ' dominant-baseline fill fill-opacity fill-rule filter flood-color flood-opacity font-family font-size font-style'
    ' font-weight gradienttransform letter-spacing marker-end marker-mid marker-start mask opacity overflow paint-order'
    ' patterntransform stop-color stop-opacity stroke stroke-dasharray stroke-dashoffset stroke-linecap'
    ' stroke-linejoin stroke-miterlimit stroke-opacity stroke-width text-anchor text-decoration transform'
    ' vector-effect visibility word-spacing writing-mode'.split()
)
_DRAWINGS_AND_FORMULAS = frozenset({'svg', 'math'})
_PICTURES_IN_DRAWINGS = frozenset({'image', 'feimage'})
_ATTRIBUTES_WITH_A_SHOWN_FILE = frozenset({'src', 'poster'})
_TAGS_WITH_MEDIA_OF_WEBSITES = _MEDIA_TAGS | _PICTURES_IN_DRAWINGS | {'img', 'input', 'source'}

_ADDRESSES_OF_LINKS = re.compile(r'(?:https?:|mailto:|tel:|#)', re.IGNORECASE)
# Without a user name, a backslash and signs that a browser reads in another way than find_path_on_moodle()
_ADDRESS_OF_A_WEBSITE = re.compile(r'https?://[\w.-]+(?::\d+)?(?:/[^\\?#]*)?(?:[?#].*)?', re.IGNORECASE | re.DOTALL)
# A playlist names addresses on other servers.
_MEDIA_IN_THE_PAGE = re.compile(r'data:(?:image|audio|video)/(?![^,;]*(?:mpegurl|dash))', re.IGNORECASE)
_PICTURE_IN_THE_PAGE = re.compile(r'data:image/', re.IGNORECASE)
_TEXTAREA = re.compile(r'<textarea\b[^<>]*>.*?(?:</textarea|\Z)', re.IGNORECASE | re.DOTALL)
# In a style or a script CDATA does not hold text.
_STYLE_SCRIPT_OR_CDATA = re.compile(
    r'<(style|script)\b[^<>]*(?<!/)>.*?(?:</\1|\Z)|<!\[CDATA\[(?P<text>.*?)\]\]>', re.IGNORECASE | re.DOTALL
)

# For example `sesskey`, `wstoken` and the `key` of a login without a password
_NAME_OF_A_SECRET = re.compile(r'\w*(?:token|key|password)', re.IGNORECASE)
_SECRET_IN_PATH = re.compile(r'(?P<script>/tokenpluginfile\.php|/rss/file\.php/\d+)/[^/]*', re.IGNORECASE)

# A second barrier behind OfflineHtml, and the only one in the old pages that are cleaned. It can not except the Moodle,
# so a picture of the Moodle that could not be downloaded is asked for there.
_MEDIA_SOURCES = "'self' file: data: http: https:"
_CONTENT_SECURITY_POLICY = (
    f"default-src 'none'; img-src {_MEDIA_SOURCES}; media-src {_MEDIA_SOURCES}; style-src 'unsafe-inline'; "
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
    "A part of a page that loads nothing by itself but pictures, sounds and videos."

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
    beginning, end = build_frame_of_page(title, language)
    return f'{beginning}{body}{end}'


def build_frame_of_page(title: str, language: str | None = None) -> tuple[str, str]:
    "@return: What stands before and after the content of each page"
    lang = f' lang="{html.escape(language)}"' if language else ''
    return (
        f'<!DOCTYPE html>\n<html{lang}>\n<head>\n<meta charset="utf-8">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{_CONTENT_SECURITY_POLICY}">\n'
        # Otherwise a browser can look up the servers of links before a click.
        '<meta http-equiv="x-dns-prefetch-control" content="off">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<title>{html.escape(title)}</title>\n<style>{_STYLE}</style>\n</head>\n<body>\n',
        '\n</body>\n</html>\n',
    )


def has_visible_sign(text: str) -> bool:
    "Spaces, also the ones that do not break, and control and format signs can not be seen"
    return any(unicodedata.category(sign)[0] not in 'CZ' for sign in text)


def build_link(address: str, name: str = '') -> str:
    text = name if has_visible_sign(name) else _name_of_target(address)
    return f'<a href={_quote(address)}>{html.escape(text)}</a>'


def make_offline(
    text: str,
    site: PageSite,
    is_own_component: Callable[[str], bool],
    copies: Mapping[PluginFile, str] = MappingProxyType({}),
) -> OfflineHtml:
    """
    Keep only tags, attributes and addresses that are known to be harmless. Pictures, sounds and videos of other
    websites are shown from there, and everything else that another server would show becomes a link to it. The page is
    written anew from what the parser understood, and "<" is encoded everywhere else, so a browser that reads the source
    in another way than the parser finds no other tags.
    Links in place of parts of a drawing or a formula stand after it, because most tags of HTML end it for a browser. A
    style sheet that is still unsafe without its unsafe rules, or that has "<" or "&", is left out as a whole. If a
    drawing is never closed, the links in place of its parts, and of everything behind it, stand at the end of the text.
    @param is_own_component: Whether linked files of this component of Moodle belong to the page, like `mod_lesson`.
        Files that are shown always do.
    @param copies: The address of an equal file that the page shows in place of this one
    """
    parser = _OfflineParser(_Addresses(site, is_own_component, copies))
    parser.read(text)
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
            is_of_page = self._is_own_component(_component_of(file_url))
            return _Target(self._for_browser(file_url, address), file_url if is_of_page else None)
        return _Target(self._without_secrets(address)) if _ADDRESSES_OF_LINKS.match(address) else None

    def find_shown_file(self, address: str) -> _Target | None:
        "@return: None for everything that is neither a file of the Moodle nor in the page itself"
        address = as_browsers_read(address)
        if _MEDIA_IN_THE_PAGE.match(address):
            return _Target(address)
        address = self._to_absolute(address)
        file_url = self._find_file(address)
        if file_url is None:
            return None
        copy_url = self._copies.get(parse_pluginfile_url(file_url))
        file_url = (copy_url and self._find_file(copy_url)) or file_url
        return _Target(self._for_browser(file_url, address), file_url)

    def find_media_of_a_website(self, address: str) -> _Target | None:
        "@return: None for everything that is not surely on another website, like a page of the Moodle"
        address = self._to_absolute(address)
        is_of_a_website = _ADDRESS_OF_A_WEBSITE.fullmatch(address) and (
            find_path_on_moodle(address, self._moodle_url) is None
        )
        return _Target(address) if is_of_a_website else None

    def is_sign_of_moodle(self, address: str) -> bool:
        "Like the flag of a question. It is no content."
        path_on_moodle = find_path_on_moodle(self._to_absolute(address), self._moodle_url) or ''
        return path_on_moodle.startswith(('theme/image.php', 'pix/'))

    def _find_file(self, address: str) -> str | None:
        return build_download_url(self._moodle_url, address)

    def _for_browser(self, file_url: str, address: str) -> str:
        """
        Written from the address of the Moodle, because the one in the text can have a key or another scheme. Of that
        one only the fragment stays, like the page of a PDF or the time in a video.
        """
        site = self._moodle_url.url_for_links
        _, number_sign, fragment = address.partition('#')
        path = file_url.removeprefix(f'{site}webservice/pluginfile.php')
        return f'{site}pluginfile.php{path}{number_sign if fragment else ""}{fragment}'

    def _to_absolute(self, address: str) -> str:
        address = as_browsers_read(address)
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
    def __init__(self, addresses: _Addresses, is_page_of_window: bool = False):
        super().__init__(convert_charrefs=True)
        self.result: list[str] = []
        self.file_urls: list[str] = []
        self._addresses = addresses
        self._is_page_of_window = is_page_of_window
        self._hidden_tag: str | None = None
        self._hidden_depth = 0
        self._style: list[str] | None = None
        self._is_in_textarea = False
        self._is_in_window = False  # In an iframe
        self._media_tag: str | None = None
        self._links_after_media: list[str] = []
        # Of each open <object>: the empty place for its link in the result, its address and the link
        self._objects: list[tuple[int, str, str]] = []
        # Where an address was written last in the result
        self._last_place_of: dict[str, int] = {}
        self._depth_of_drawing = 0
        self._after_drawing: list[str] = []
        # Only in the page of a window
        self._open_tags: list[str] = []
        self._count_of_open: Counter[str] = Counter()

    def read(self, text: str) -> None:
        text = _TEXTAREA.sub(lambda field: field[0].replace('<!', '&lt;!'), text)
        text = end_unfinished_markup(_encode_text_in_cdata(text))
        # A browser ends this at the next ">", the parser hides everything after it or raises an error.
        self.feed(text.replace('<![', '<!x'))
        self.close()
        # Moodle can send HTML whose last tags are not closed.
        self._end_style()
        self._end_textarea()
        self._end_media()
        while self._objects:
            self._end_object()
        while self._open_tags:
            self._add_end_tag(self._open_tags[-1])
        self._end_drawing()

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
        if tag in _HIDDEN_TAGS or (tag == 'title' and self._depth_of_drawing):
            self._hidden_tag, self._hidden_depth = tag, 1
            return
        if tag == 'style':
            self._style = []
            return
        attributes: dict[str, str] = {}
        for name, value in attrs:
            attributes.setdefault(name, value or '')
        # The older name, which LocalLinks does not look for
        if 'xlink:href' in attributes:
            attributes.setdefault('href', attributes.pop('xlink:href'))
        if tag in TAGS_WITH_A_WINDOW:
            self._is_in_window = tag == 'iframe'
            self._add_content_of_window(tag, attributes)
        elif tag in _ALLOWED_TAGS and not _is_secret_field(tag, attributes):
            self._is_in_textarea = tag == 'textarea'
            self._depth_of_drawing += tag in _DRAWINGS_AND_FORMULAS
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
            self._add_end_tag(tag)
            if tag == self._media_tag:
                self._end_media()
            if tag in _DRAWINGS_AND_FORMULAS and self._depth_of_drawing:
                self._depth_of_drawing -= 1
                if self._depth_of_drawing == 0:
                    self._end_drawing()

    def handle_data(self, data):
        if self._style is not None:
            self._style.append(data)
        elif self._hidden_tag is None and not self._is_in_window:
            self._add_text(data)

    def _add_text(self, text: str) -> None:
        self.result.append(html.escape(text, quote=False))

    def _add_end_tag(self, tag: str) -> None:
        if not self._is_page_of_window:
            self.result.append(f'</{tag}>')
            return
        # Otherwise its tags could end those of the page around it, or hold what follows.
        while self._count_of_open[tag]:
            innermost_tag = self._open_tags.pop()
            self._count_of_open[innermost_tag] -= 1
            self.result.append(f'</{innermost_tag}>')
            if innermost_tag == tag:
                return

    def _add_outside_of_drawing(self, parts: list[str]) -> None:
        if self._depth_of_drawing:
            self._after_drawing += parts
        else:
            self.result += parts

    def _end_drawing(self) -> None:
        self.result += self._after_drawing
        self._after_drawing = []

    def _end_style(self) -> None:
        css, left_out_addresses = select_rules(''.join(self._style or []).replace('<!x', '<!['))
        self._style = None
        # In SVG a browser finds entities and tags in it. The styles of a window would change the page around it.
        if css and not re.search('[<&]', css) and not self._is_page_of_window:
            self.result.append(f'<style>{css}</style>')
        self._add_outside_of_drawing([self._list_and_link(address) for address in left_out_addresses])

    def _end_textarea(self) -> None:
        if self._is_in_textarea:
            self._is_in_textarea = False
            self._add_end_tag('textarea')

    def _end_media(self) -> None:
        self._add_outside_of_drawing(self._links_after_media)
        self._media_tag, self._links_after_media = None, []

    def _end_object(self) -> None:
        place, address, link = self._objects.pop()
        # Often the content is a link to the same file, for browsers that can not show it.
        if self._last_place_of.get(address, -1) <= place:
            self.result[place] = link

    def _add_tag(self, tag: str, attributes: dict[str, str]) -> None:
        if tag == 'img' and not attributes.get('src'):
            attributes['src'] = attributes.get('srcset', '').strip().partition(' ')[0].rstrip(',')
        kept, left_out_addresses = self._select_attributes(tag, attributes)
        if tag in _MEDIA_TAGS:
            self._end_media()
            self._media_tag = tag
        links = [self._list_and_link(address) for address in left_out_addresses]
        if tag not in _CELLS:
            self._add_outside_of_drawing(links)
        has_no_file = 'src' not in kept and (attributes.get('src') or tag in ('source', 'track'))
        if has_no_file:
            self._add_link_to_left_out_file(tag, attributes)
        if not has_no_file or tag in _MEDIA_TAGS:
            self.result.append(f'<{tag}{"".join(f" {name}={_quote(value)}" for name, value in kept.items())}>')
            if self._is_page_of_window and tag not in VOID_TAGS:
                self._open_tags.append(tag)
                self._count_of_open[tag] += 1
        if tag in _CELLS:
            self._add_outside_of_drawing(links)

    def _add_link_to_left_out_file(self, tag: str, attributes: dict[str, str]) -> None:
        "Of a picture, a button with a picture, a video or a sound"
        address = attributes.get('src', '')
        if tag in ('source', 'track') or tag in _MEDIA_TAGS:
            self._links_after_media.append(self._list_and_link(address))
        else:
            self._add_outside_of_drawing([self._list_and_link(address, attributes.get('alt', ''))])

    def _select_attributes(self, tag: str, attributes: dict[str, str]) -> tuple[dict[str, str], list[str]]:
        """
        @return: Those that may stay, with the addresses for the page, and the addresses that need a link instead. The
            files behind the first ones are listed.
        """
        kept: dict[str, str] = {}
        left_out_addresses = []
        for name, value in attributes.items():
            if name in _PLAIN_ATTRIBUTES or re.fullmatch('aria-[a-z]+', name):
                kept[name] = value
            elif name == 'name' and tag in ('a', 'map'):
                kept[name] = value
            elif name == 'style' or name in _CSS_ATTRIBUTES:
                css, addresses = select_declarations(value)
                left_out_addresses += addresses
                if css.strip():
                    kept[name] = css
            elif name == 'background' and '/' in value:  # Some write a colour into it.
                left_out_addresses.append(value)
            elif name == 'href' or name in _ATTRIBUTES_WITH_A_SHOWN_FILE:
                target = self._find_target(tag, name, value)
                if target is not None:
                    self._list_file_of(target)
                    self._last_place_of[target.address] = len(self.result)
                    kept[name] = target.address
                elif name == 'poster' or (name == 'href' and tag not in _TAGS_OF_LINKS):
                    left_out_addresses.append(value)
        return kept, left_out_addresses

    def _find_target(self, tag: str, attribute: str, address: str) -> _Target | None:
        if tag in _TAGS_OF_LINKS:
            return self._addresses.find_link_target(address) if attribute == 'href' else None
        if attribute == 'href' and address.strip().startswith('#'):
            # In SVG, for example a shape that is used again
            return _Target(address.strip())
        is_shown = attribute in _ATTRIBUTES_WITH_A_SHOWN_FILE or tag in _PICTURES_IN_DRAWINGS
        if not is_shown:
            return None
        target = self._addresses.find_shown_file(address)
        if target is None and tag in _TAGS_WITH_MEDIA_OF_WEBSITES:
            target = self._addresses.find_media_of_a_website(address)
        return target

    def _list_file_of(self, target: _Target) -> None:
        if target.file_url is not None:
            self.file_urls.append(target.file_url)

    def _add_content_of_window(self, tag: str, attributes: dict[str, str]) -> None:
        # Only one level, so that windows in windows cost neither much time nor too many nested calls
        if tag == 'iframe' and attributes.get('srcdoc') and not self._is_page_of_window:
            page = _OfflineParser(self._addresses, is_page_of_window=True)
            page.read(attributes['srcdoc'])
            self._add_outside_of_drawing(page.result)
            self.file_urls += page.file_urls
            return
        address = attributes.get(TAGS_WITH_A_WINDOW[tag], '')
        replacement = self._list_and_link(address, attributes.get('title', ''))
        if tag == 'object':
            target = self._addresses.find_shown_file(address) or self._addresses.find_link_target(address)
            link = '' if self._depth_of_drawing else replacement
            self._objects.append((len(self.result), target.address if target is not None else '', link))
            self.result.append('')
        if tag != 'object' or self._depth_of_drawing:
            self._add_outside_of_drawing([replacement])

    def _list_and_link(self, address: str, name: str = '') -> str:
        """
        List the file, if it belongs to the page, and note that its address is written at this place.
        @return: In place of something that the page does not show: a link, or the picture if the page itself has it
        """
        address = as_browsers_read(address)
        if _PICTURE_IN_THE_PAGE.match(address):
            self._last_place_of[address] = len(self.result)
            return f'<img src={_quote(address)} alt={_quote(name)}>'
        shown_file = self._addresses.find_shown_file(address)
        if shown_file is not None:
            self._list_file_of(shown_file)
            address = shown_file.address
        target = self._addresses.find_link_target(address)
        is_on_a_server = target is not None and re.match(r'https?://', target.address, re.IGNORECASE)
        if not is_on_a_server or self._addresses.is_sign_of_moodle(address):
            return html.escape(name)
        self._list_file_of(target)
        self._last_place_of[target.address] = len(self.result)
        return build_link(target.address, name)


def _encode_text_in_cdata(text: str) -> str:
    "So that a tag or a `>` in it does not count as one"

    def encode(found: re.Match) -> str:
        return found[0] if found['text'] is None else html.escape(found['text'], quote=False)

    # Behind the last end, the search for the end of each start would take long.
    before, end, after = text.rpartition(']]>')
    return _STYLE_SCRIPT_OR_CDATA.sub(encode, before + end) + after


def as_browsers_read(address: str) -> str:
    return re.sub(r'[\t\r\n]', '', address).strip()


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
