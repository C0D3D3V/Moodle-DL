"""By itself a saved page loads only pictures, sounds and videos, whatever a teacher or Moodle put into it."""

import html
import re

import pytest

from moodle_dl.moodle.former_addresses import FormerAddresses
from moodle_dl.moodle.offline_page import PageSite, build_page, make_offline
from moodle_dl.types import MoodleURL
from tests.run_time import UNFINISHED_MARKUP, check_that_work_grows_with_length
from tests.saved_pages import assert_every_browser_finds_the_same_tags, find_loaded_addresses

MOODLE = MoodleURL(use_http=False, domain='moodle.invalid', path='/')
PICTURE = 'https://moodle.invalid/pluginfile.php/5/question/questiontext/1/2/3/a%20b.png'
DOWNLOAD = PICTURE.replace('/pluginfile.php', '/webservice/pluginfile.php')


def convert(text):
    return make_offline(text, PageSite(MOODLE, FormerAddresses(MOODLE)), lambda component: component == 'question')


@pytest.mark.parametrize(
    'text',
    [
        '<img src="https://evil.invalid/a.png">',
        "<IMG SRC='https://evil.invalid/a.png' alt=x>",
        '<img src=//evil.invalid/a.png>',
        '<img src="\\\\evil.invalid\\a.png">',
        '<img src="file://evil.invalid/a.png">',
        '<img src="&#104;ttps://evil.invalid/a.png">',
        '<img src=" \n https://evil.invalid/a.png">',
        f'<img src="{PICTURE}" srcset="https://evil.invalid/a.png 2x">',
        f'<img src="{PICTURE}" onload="fetch(1)">',
        '<script>fetch("https://evil.invalid")</script>',
        '<script src="https://evil.invalid/a.js"></script>',
        '<script/src="https://evil.invalid/a.js"></script>',
        '<iframe src="https://evil.invalid/"><img src="https://evil.invalid/a.png"></iframe>',
        '<object data="https://evil.invalid/"><embed src="https://evil.invalid/"></object>',
        '<link rel="stylesheet" href="https://evil.invalid/a.css"><base href="https://evil.invalid/">',
        '<meta http-equiv="refresh" content="0; url(https://evil.invalid/)">',
        '<style>@import "https://evil.invalid/a.css";</style>',
        '<style>p { background: u\\72l(https://evil.invalid/a.png) }</style>',
        '<p style="background: url(https://evil.invalid/a.png)">text</p>',
        '<table background="https://evil.invalid/a.png"><tr><td>text</td></tr></table>',
        '<video poster="https://evil.invalid/a.png" src="https://evil.invalid/a.mp4"></video>',
        '<video><source src="https://evil.invalid/a.mp4"><track src="https://evil.invalid/a.vtt"></video>',
        '<audio><source src="https://evil.invalid/a.mp3">',
        '<form action="https://evil.invalid/"><input type="image" src="https://evil.invalid/a.png"></form>',
        '<button formaction="https://evil.invalid/">text</button>',
        '<svg><image href="https://evil.invalid/a.png"/><use xlink:href="https://evil.invalid/a.svg#b"/></svg>',
        '<svg><rect fill="url(https://evil.invalid/a.svg#b)"/></svg>',
        '<![if IE]><img src="https://evil.invalid/a.png"><![endif]>',
        '<!-- <img src="https://evil.invalid/a.png"> -->',
        '<img src="https://evil.invalid/a.png"',
        '<a href="https://evil.invalid/" ping="https://evil.invalid/">text</a>',
        '<img src="https://moodle.invalid/theme/image.php/boost/core/1/i/flag" alt="">',
        '<img src="https://moodle.invalid/mod/quiz/view.php?id=1">',
        *(
            f'<{tag}{end}><p title="</{tag}>{markup}">x</p>'
            for tag in ('textarea', 'title', 'xmp', 'noembed', 'noframes', 'noscript', 'iframe', 'style', 'plaintext')
            for end in ('', '/', ' /', '\n/')
            for markup in (
                "<meta http-equiv=refresh content='0;url=https://evil.invalid/'>",
                '<img src=file://evil.invalid/a.png>',
            )
        ),
        '<svg><title><p title="</title><img src=https://evil.invalid/a.png>">x</p></title></svg>',
        '<math><annotation-xml encoding="text/html"><img src=https://evil.invalid/a.png></annotation-xml></math>',
        '<svg><style>p{background:u&#114;l(file://evil.invalid/a.png)}</style></svg>',
        '<svg><style>p{background:u&#114;l(https://evil.invalid/a.png)}</style></svg>',
        '<svg><image href="#"><set attributeName="href" to="file://evil.invalid/a.png"/></image></svg>',
        '<svg><image><animate attributeName="href" values="https://evil.invalid/a.png;#"/></image></svg>',
        '<svg><filter id="a"><feImage href="https://evil.invalid/a.png"/></filter></svg>',
        '<svg><rect mask="u\\72l(file://evil.invalid/a.svg#b)"/></svg>',
        '<svg><rect filter="URL( \'file://evil.invalid/a.svg#b\' )"/></svg>',
        '<style>@font-face { font-family: a; src: url(file://evil.invalid/a.woff) }</style>',
        '<style>p { background: image-set("https://evil.invalid/a.png" 1x) }</style>',
        '<style>p { background: cross-fade("https://evil.invalid/a.png", red) }</style>',
        '<style>p { background: url(#a) } q { background: url("https://evil.invalid/a.png") }</style>',
        '<p style="background: new-function(\'https://evil.invalid/a.png\')">x</p>',
        '<img src="file://moodle.invalid/evil.png">',
        '<embed src="file://evil.invalid/a.pdf"><object data="file://evil.invalid/a.pdf"></object>',
        '<img src="data:image/png;base64,AA" \x00onerror="fetch(\'https://evil.invalid\')">',
        '<body background="https://evil.invalid/a.png" onload="fetch(\'https://evil.invalid\')">',
        '<new-tag src="https://evil.invalid/a.png" href="https://evil.invalid/">x</new-tag>',
        '<p new-attribute="https://evil.invalid/a.png">x</p>',
        '<p aria-x"onload="fetch(\'https://evil.invalid\')">x</p>',
        '<p style="color:red;background:url(\'https://evil.invalid/a;b.png\');width:1px">x</p>',
        '<p style="a:\';background:url(https://evil.invalid/a.png);b:\'">x</p>',
        '<p style="a:(;background:image-set(\'https://evil.invalid/a.png\' 1x);b:)">x</p>',
        '<p style="color:red;/*;*/background:u/**/rl(https://evil.invalid/a.png)">x</p>',
        '<p style="color:red;background:\\75rl(https://evil.invalid/a.png)">x</p>',
        '<p style="background:-webkit-image-set(url(https://evil.invalid/a.png) 1x);color:red">x</p>',
        '<p style="background:-webkit-image-set(\'https://evil.invalid/a.png\' 1x);color:red">x</p>',
        '<p style="background:url(data:image/png;base64,AA),url(https://evil.invalid/a.png)">x</p>',
        '<p style="background:url(url(data:image/png;base64,AA)https://evil.invalid/a.png)">x</p>',
        '<p style="filter:url(\'data:image/svg+xml;base64,AA#https://evil.invalid/\')">x</p>',
        '<table><tr><td style="background:url(https://evil.invalid/a)" background="//evil.invalid/b">x</td></table>',
        '<style><!-- @import "https://evil.invalid/a.css"; p { background: url(//evil.invalid/a) } --></style>',
        '<style><!-- p { color: red } --><!-- @import "https://evil.invalid/a.css"; --></style>',
        '<style>@font-face{src:url(https://evil.invalid/a)}@im@font-face{}port "https://evil.invalid/a.css";</style>',
        '<style>@media all { @font-face { src: url("https://evil.invalid/}a.woff") } p { color: red } }</style>',
        '<style>p { a: "}"; background: url("https://evil.invalid/a.png") } q { color: red }</style>',
        '<svg><switch><foreignObject><img src="https://evil.invalid/a.png"><style>@import "//evil.invalid";</style>'
        '<iframe src="https://evil.invalid/"></iframe></foreignObject><image href="https://evil.invalid/b.png"/></switch>',
        '<svg><foreignObject requiredExtensions="//evil.invalid"><p title="</foreignObject><img src=//evil.invalid>">',
        '<svg><foreignObject/><textarea><p title="</textarea><img src=https://evil.invalid/a.png>">',
        '<svg><switch><style><a title="</style><img src=https://evil.invalid/a.png>"></switch></svg>',
        '<math><mtext><svg><foreignObject><math><mglyph><style></math><img src=https://evil.invalid/a.png></style>',
        '<math><annotation-xml encoding="text/html"><svg><foreignObject><img src=//evil.invalid/a></math>'
        '<img src=//evil.invalid/b>',
        '<iframe srcdoc="<img src=https://evil.invalid/a.png><script src=https://evil.invalid/a.js></script>"></iframe>',
        '<iframe srcdoc="&lt;iframe srcdoc=\'&amp;lt;img src=https://evil.invalid/a.png>\'>"></iframe>',
        '<iframe srcdoc="<textarea><style><!-- <svg>" src="//evil.invalid/"></iframe><img src=//evil.invalid/a>',
        '<object data="data:text/html,<img src=https://evil.invalid/a.png>"></object>',
        '<embed src="data:image/png,&quot; onerror=&quot;fetch(\'https://evil.invalid\')">',
        f'<video src="{PICTURE}#&quot; onerror=&quot;fetch(\'https://evil.invalid\')"></video>',
        '<textarea><![CDATA[</textarea><img src=https://evil.invalid/a.png>]]></textarea>',
        '<svg><style><![CDATA[@import "https://evil.invalid/a.css"; p{fill:url(//evil.invalid/a)}]]></style></svg>',
        '<svg><style>@im<![CDATA[port "https://evil.invalid/a.css";]]></style></svg>',
        '<svg><text><![CDATA[<img src=https://evil.invalid/a.png>]]></text></svg>',
        '<svg><filter><feImage xlink:href="//evil.invalid/a.png" href="file://evil.invalid/b.png"/></filter></svg>',
        '<style>@layer a { @import "https://evil.invalid/a.css"; p { background: url(//evil.invalid/a) } }</style>',
        '<style>@container (width > 1px) { p { background: image-set("https://evil.invalid/a.png" 1x) } }</style>',
        '<math><mi style="background:url(https://evil.invalid/a.png)">x</mi></math>',
        '<iframe srcdoc="</div><svg><image href=//evil.invalid/a.png><style>@import \'//evil.invalid\'"></iframe>',
        '<video src="data:application/x-mpegurl,https://evil.invalid/a.ts"></video>',
        '<video src="data:video/mpegurl,https://evil.invalid/a.ts"></video>',
        '<img src="https:/evil.invalid/a.png"><img src="https:evil.invalid/a.png"><img src="https:///evil.invalid/a">',
        '<img src="https:\\\\evil.invalid\\a.png"><img src="https://evil.invalid\\@moodle.invalid/a.png">',
        '<img src="\x01//evil.invalid/a.png"><img src="\x00file://evil.invalid/a"><img src="\x1fhttps://evil.invalid/a">',
        '<img src="view-source:https://evil.invalid/a"><img src="blob:https://evil.invalid/a"><img src="ftp://evil.invalid">',
        '<img src="///evil.invalid/a.png"><img src="/\\evil.invalid/a.png"><img src="/\t/evil.invalid/a.png">',
        '<img src="C:\\a.png"><img src="/etc/a.png"><img src="../../a.png"><video src="smb://evil.invalid/a"></video>',
        '<image src="https://evil.invalid/a.png"><picture><source srcset="//evil.invalid/a.png"><img></picture>',
        '<svg><use href="https://evil.invalid/a.svg#b"/></svg>',
        '<svg><script href="https://evil.invalid/a.js"/><font-face-uri href="https://evil.invalid/a.woff"/></svg>',
        '<embed type="image/png" src="https://evil.invalid/a.png"><portal src="https://evil.invalid/"></portal>',
        '<div src="https://evil.invalid/a.png" poster="https://evil.invalid/a.png" href="https://evil.invalid/a">x</div>',
        '<img lowsrc="https://evil.invalid/a.png" dynsrc="https://evil.invalid/a" longdesc="https://evil.invalid/a">',
    ],
)
def test_only_pictures_sounds_and_videos_are_loaded_from_websites(text):
    "The policy of the page is not needed for it."
    result = convert(text)

    assert_every_browser_finds_the_same_tags(result.html)
    media_of_websites, other_addresses = find_loaded_addresses(result.html)
    for address in media_of_websites:
        assert re.match(r'https?://(evil\.invalid/|moodle\.invalid/(?!mod/|theme/))', address), address
    for address in other_addresses:
        assert address.startswith(('data:image/', '#')), address


@pytest.mark.parametrize(
    ('text', 'shown'),
    [
        ('<img src="https://other.invalid/a.png" alt="A">', '<img src="https://other.invalid/a.png" alt="A">'),
        ('<img src="http://other.invalid:8080/a b?c=\\&amp;d#e">',) * 2,
        ('<img src="//other.invalid/a.png">', '<img src="https://other.invalid/a.png">'),
        ('<img srcset="https://other.invalid/a.png 2x">', '<img src="https://other.invalid/a.png">'),
        ('<img src="https://b\u00fccher.invalid/a.png">',) * 2,
        ('<audio controls=""><source src="https://other.invalid/a.mp3"></audio>',) * 2,
        ('<video poster="https://other.invalid/a.png" src="https://other.invalid/a.mp4"></video>',) * 2,
        (
            '<svg><image href="https://other.invalid/a.png"/></svg>',
            '<svg><image href="https://other.invalid/a.png"></image></svg>',
        ),
    ],
)
def test_pictures_sounds_and_videos_of_other_websites_are_shown_from_there(text, shown):
    result = convert(text)

    assert (result.html, result.file_urls) == (shown, [])


def test_frame_of_another_website_becomes_a_link():
    result = convert(
        '<iframe src="https://video.invalid/1"></iframe><iframe src="//video.invalid/2" title="A &lt;b&gt;">'
    )

    assert result.html == (
        '<a href="https://video.invalid/1">video.invalid/1</a><a href="https://video.invalid/2">A &lt;b&gt;</a>'
    )


@pytest.mark.parametrize(
    'address',
    [
        'https://moodle.invalid/mod/quiz/view.php?id=1',
        'http://MOODLE.invalid.:80/course/../mod/quiz/view.php?id=1',
        'https://moodle.invalid:/mod/quiz/view.php',
        'https://moodle.invalid\\mod\\quiz\\view.php',
        'https://moodle%2Einvalid/mod/quiz/view.php',
        'https://moodle\u3002invalid/mod/quiz/view.php',
        'https://\uff4doodle.invalid/mod/quiz/view.php',
        'https://moo\u00addle.invalid/mod/quiz/view.php',
        'https://me:secret@moodle.invalid/mod/quiz/view.php',
        'https://me@other.invalid/a.png',
        'https://moodle.invalid/%6dod//quiz/./view.php',
        'https://old.invalid/mod/quiz/view.php',
        'mod/quiz/view.php',
    ],
)
def test_page_of_the_moodle_is_never_loaded_as_a_picture(address):
    "Also if its address is written in another way. Moodle could log a view."
    old = MoodleURL(use_http=False, domain='old.invalid', path='/')

    for text in (f'<img src="{address}">', f'<video src="{address}"></video>', f'<svg><image href="{address}"/></svg>'):
        result = make_offline(text, PageSite(MOODLE, FormerAddresses(MOODLE, [old])), lambda _component: True)
        assert find_loaded_addresses(result.html) == ([], [])


RASTER = 'data:image/png;base64,AA/+A='


def test_only_the_picture_behind_a_text_becomes_a_link():
    "Its other styles can say where a label belongs."
    link = f'<a href="{PICTURE}">moodle.invalid/pluginfile.php/5/question/questiontext/1/2/3/a%20b.png</a>'

    for address in (PICTURE, f"'{PICTURE}'", f'&quot;{PICTURE}&quot;'):
        result = convert(f'<div style="width:9px;background-image:url({address});color: red">x</div>')
        assert result.html == f'{link}<div style="width:9px;color: red">x</div>'
        assert result.file_urls == [DOWNLOAD]
    assert convert(f'<table background="{PICTURE}"><tr><td background="{PICTURE}">x</td></tr></table>').html == (
        f'{link}<table><tr><td>{link}x</td></tr></table>'
    )
    assert convert('<p style="background:url(a.png)">x</p>').html == (
        '<a href="https://moodle.invalid/a.png">moodle.invalid/a.png</a><p>x</p>'
    )
    assert convert('<p style="background:image-set(&quot;https://other.invalid/a&quot; 1x)">x</p>').html == (
        '<a href="https://other.invalid/a">other.invalid/a</a><p>x</p>'
    )
    assert convert('<table background="red"><tr><td>x</td></tr></table>').html == '<table><tr><td>x</td></tr></table>'


@pytest.mark.parametrize(
    'css',
    [
        f'width:9px;background:url({RASTER});color:red',
        f"background:url('{RASTER}') no-repeat",
        'background:-webkit-linear-gradient(top,red,blue);color:blue',
    ],
)
def test_styles_that_load_nothing_stay(css):
    assert convert(f'<p style="{css}">x</p>').html == f'<p style="{css.replace(chr(39), "&#x27;")}">x</p>'


def test_rules_of_a_style_sheet_stay_without_those_that_load_something():
    word = '/* Fonts */ @font-face {font-family:a; src:url(a.woff)} td {border:1px solid} @page W {size:1cm}'

    assert convert(f'<style><!-- {word} --></style>').html == '<style> /**/  td {border:1px solid}  </style>'
    groups = '@layer a{p{color:red}} @container (width>1px){p{top:0}} @media print{p{left:0}}'
    assert convert(f'<style>@page{{size:1cm}}{groups}</style>').html == f'<style>{groups}</style>'
    assert convert(f'<style>td {{color:red; background:url({PICTURE})}} p {{top:0}}</style>').html.startswith(
        f'<style>td {{color:red}} p {{top:0}}</style><a href="{PICTURE}">'
    )


@pytest.mark.parametrize(
    'comment',
    [
        '/* made by me@uni.invalid */',
        '/*! @license MIT */',
        '/* @import old */',
        '/* see url(x) */',
        '/* a & b, 1 < 2 */',
        '/* } */',
    ],
)
def test_comment_in_a_style_sheet_costs_no_rule(comment):
    rules = '.a{fill:#fff} .b{fill:red}'

    assert convert(f'<svg><style>{comment}{rules}</style></svg>').html == f'<svg><style>/**/{rules}</style></svg>'


def test_label_in_a_drawing_does_not_end_it():
    drawing = (
        '<svg width="9"><switch><foreignobject requiredfeatures="http://www.w3.org/TR/SVG11/feature#Extensibility"'
        ' width="5"><div>Node</div></foreignobject><text>Node</text></switch><rect width="3"></rect></svg>'
    )

    assert convert(drawing).html == drawing


def test_drawing_keeps_its_styles_also_if_a_program_has_wrapped_them():
    drawing = '<svg><style>{}</style><rect class="a"></rect></svg>'

    for start, end in (('<![CDATA[', ']]>'), ('/*<![CDATA[*/', '/*]]>*/')):
        result = convert(drawing.format(f'{start}.a{{fill:#fff;stroke:red}}{end}'))
        assert result.html.replace('/**/', '') == drawing.format('.a{fill:#fff;stroke:red}')


@pytest.mark.parametrize('text', ['a & b', 'a>b and c', 'a]b > <c> &amp;'])
def test_text_in_cdata_stays_as_it_is(text):
    result = convert(f'<svg><text><![CDATA[{text}]]></text><g/></svg><script>//<![CDATA[\n1\n//]]></script>x')

    assert result.html == f'<svg><text>{html.escape(text)}</text><g></g></svg>x'


def test_text_behind_a_section_that_never_ends_stays():
    assert convert('<p>a</p><![CDATA[x><p>b</p>').html.endswith('<p>b</p>')


def test_title_of_a_part_of_a_drawing_is_no_part_of_its_label():
    result = convert('<svg><title/><text><title>tip</title>Label</text></svg>')

    assert result.html == '<svg><text>Label</text></svg>'


def test_picture_in_a_drawing_is_downloaded():
    for name in ('href', 'xlink:href'):
        result = convert(f'<svg><image {name}="{PICTURE}"/><filter><feImage {name}="{PICTURE}"/></filter></svg>')
        assert result.html == (
            f'<svg><image href="{PICTURE}"></image><filter><feimage href="{PICTURE}"></feimage></filter></svg>'
        )
        assert result.file_urls == [DOWNLOAD]


VECTOR = 'data:image/svg+xml,AA'


@pytest.mark.parametrize(
    'part',
    [
        '<use xlink:href="{}"/>',
        '<rect mask="url({})"/>',
        '<rect style="mask:url({})"/>',
        '<style>rect{{mask:url({})}}</style>',
        '<object data="{}"></object>',
        '<iframe src="{}"></iframe>',
        '<video><track src="{}"></video>',
        '<foreignObject><table><td background="{}"></td></table></foreignObject>',
        '<svg><embed src="{}"></svg>',
    ],
)
def test_what_a_drawing_or_formula_can_not_show_stands_after_it(part):
    "A tag of HTML inside of it would end it for a browser."
    link = '<a href="https://other.invalid/a.svg">other.invalid/a.svg</a>'
    for tag in ('svg', 'math'):
        shown, end, after = convert(
            f'<{tag}>{part.format("https://other.invalid/a.svg")}<g/></{tag}>x'
        ).html.rpartition(f'</{tag}>')
        assert (end, after) == (f'</{tag}>', f'{link}x')
        assert '<a' not in shown


def test_picture_of_the_page_itself_stands_after_a_drawing():
    for part in (f'<rect mask="url({VECTOR})"/>', f'<object data="{VECTOR}"></object>', f'<embed src="{VECTOR}">'):
        result = convert(f'<svg>{part}<g/></svg>')
        assert result.html.endswith(f'<g></g></svg><img src="{VECTOR}" alt="">')
        assert result.html.count('<img') == 1


def test_link_in_place_of_a_part_is_there_also_if_the_drawing_has_no_end():
    assert '<a href="https://other.invalid/a">' in convert('<svg><use href="https://other.invalid/a">').html


def test_picture_of_the_page_itself_is_shown_in_place_of_a_window():
    picture = f'<img src="{RASTER}" alt="">'

    assert convert(f'<object data="{RASTER}"></object><embed src="{RASTER}">').html == picture * 2
    assert convert(f'<object data="{RASTER}">{picture}</object>').html == picture


def test_page_in_a_window_is_part_of_the_page():
    result = convert(f'<iframe srcdoc="<p>Text</p><img src=\'{PICTURE}\'>"></iframe><p>after</p>')

    assert (result.html, result.file_urls) == (f'<p>Text</p><img src="{PICTURE}"><p>after</p>', [DOWNLOAD])


def test_page_in_a_window_does_not_change_the_page_around_it():
    def show(page):
        return convert(f'<div><iframe srcdoc="{page}"></iframe>after</div>').html

    assert show('<style>p{color:red}</style><p>in</p>') == '<div><p>in</p>after</div>'
    assert show('<table><tr><td><b>in') == '<div><table><tr><td><b>in</b></td></tr></table>after</div>'
    assert show('</div>in<p><b>x</p></b>') == '<div>in<p><b>x</b></p>after</div>'
    assert show('<textarea>in') == '<div><textarea>in</textarea>after</div>'


def test_playlist_in_the_page_is_left_out():
    "It names addresses on other servers."
    for media_type in ('audio/mpegurl', 'video/vnd.apple.mpegurl', 'video/x-mpegurl;base64', 'video/dash+xml'):
        assert convert(f'<video controls src="data:{media_type},AA"></video>').html == '<video controls=""></video>'
    for sign in ('&#9;', '&#10;', '&#13;', '\n'):
        assert 'src=' not in convert(f'<video src="da{sign}ta:video/vnd.apple.mpe{sign}gurl,AA"></video>').html
    assert 'src=' in convert('<video src="data:video/mp4;base64,AA"></video>').html


@pytest.mark.parametrize(
    ('start', 'part', 'end'),
    [
        ('<style>url(x)@', 'a', '</style>'),
        ('<style>url(x)', '@a ', '</style>'),
        ('<style>url(x)', '/*', '</style>'),
        ('<p style="', 'url(', '">x</p>'),
        ('', '<object data="https://other.invalid/a">', ''),
        ('<iframe srcdoc="', '<b></i>', '"></iframe>'),
        ('', '<svg><image href="https://other.invalid/a">', ''),
        ('<img src="https://', 'a.', '">'),
        ('<img src="https://a/', '?', '">'),
        ('', '<svg><title>', ''),
        ('', '<![CDATA[', ''),
        ('', '<![CDATA[', ']]>'),
        *(('', part, '') for part in UNFINISHED_MARKUP),
        *(('<iframe srcdoc="', html.escape(part), '"></iframe>') for part in UNFINISHED_MARKUP),
    ],
)
def test_time_grows_with_the_length_of_a_text(start, part, end):
    check_that_work_grows_with_length(lambda length: convert(start + part * (length // len(part)) + end))


def test_many_windows_in_windows_cost_no_error():
    text = '<p>x</p>'
    for _ in range(300):
        text = f'<iframe srcdoc="{text.replace("&", "&amp;").replace(chr(34), "&quot;")}"></iframe>'
        if len(text) > 1_000_000:
            break

    assert 'srcdoc' not in convert(text).html


def test_time_of_a_video_and_page_of_a_file_stay():
    result = convert(f'<video src="{PICTURE}#t=10,20"></video><iframe src="{PICTURE}#page=3"></iframe>')

    assert f'<video src="{PICTURE}#t=10,20">' in result.html
    assert f'<a href="{PICTURE}#page=3">' in result.html
    assert result.file_urls == [DOWNLOAD]


def test_formula_for_programs_is_left_out():
    formula = '<math><semantics><mi>x</mi>{}</semantics></math>'

    result = convert(formula.format('<annotation-xml encoding="MathML-Content"><ci>x</ci></annotation-xml>'))

    assert result.html == formula.format('')


def test_markup_that_was_typed_into_a_field_stays():
    assert convert('<textarea>a <![CDATA[ b</textarea>').html == '<textarea>a &lt;![CDATA[ b</textarea>'


def test_files_of_the_moodle_are_listed_once_and_keep_their_address():
    other_link = 'https://moodle.invalid/pluginfile.php/5/mod_resource/content/0/book.pdf'

    result = convert(f'<img src="{PICTURE}"><img src="{PICTURE}"><a href="{PICTURE}">x</a><a href="{other_link}">y</a>')

    assert result.file_urls == [DOWNLOAD]
    assert result.html.count(f'"{PICTURE}"') == 3


def test_text_and_harmless_tags_stay():
    text = (
        '<p class="a" style="color: rgb(1, 2, 3)">1 &lt; 2 &amp; &#8364; <b>x</b><br/></p>\n'
        '<svg viewBox="0 0 1 1"><g transform="scale(2)"><rect fill="url(#a)"/></g></svg>'
        '<style>p > b { color: red }</style>'
        '<img src="data:image/png;base64,AAAA" alt=""><math><mfrac><mi>x</mi><mn>2</mn></mfrac></math>'
        '<a href="https://example.invalid/?a=1&amp;b=2">link</a><input type="text" value="a &quot;b&quot;" readonly>'
    )

    assert convert(text).html == (
        '<p class="a" style="color: rgb(1, 2, 3)">1 &lt; 2 &amp; \u20ac <b>x</b><br></p>\n'
        '<svg viewbox="0 0 1 1"><g transform="scale(2)"><rect fill="url(#a)"></rect></g></svg>'
        '<style>p > b { color: red }</style>'
        '<img src="data:image/png;base64,AAAA" alt=""><math><mfrac><mi>x</mi><mn>2</mn></mfrac></math>'
        '<a href="https://example.invalid/?a=1&amp;b=2">link</a>'
        '<input type="text" value="a &quot;b&quot;" readonly="">'
    )


@pytest.mark.parametrize('end', ['', '/'])
def test_typed_text_in_a_field_stays_and_the_field_ends(end):
    result = convert(f'<textarea rows="2"{end}>1 < 2 &amp; <b>x</b>')

    assert '<textarea rows="2">' in result.html
    assert result.html.count('</textarea>') == 1
    assert '1 &lt; 2 &amp; ' in result.html


@pytest.mark.parametrize('scheme', ['file', 'ftp', 'http'])
def test_picture_with_another_scheme_is_read_from_the_moodle(scheme):
    "With `file:`, Windows would open a network folder of this name."
    result = convert(f'<img src="{PICTURE.replace("https", scheme)}">')

    assert (result.html, result.file_urls) == (f'<img src="{PICTURE}">', [DOWNLOAD])


def test_keys_and_tokens_are_left_out():
    result = convert(
        '<a href="https://moodle.invalid/mod/x/a.php?sesskey=SECRET&amp;id=2&amp;wstoken=SECRET#b">a</a>'
        '<a href="/admin/tool/mobile/autologin.php?userid=2&amp;key=SECRET">b</a>'
        '<img src="https://moodle.invalid/tokenpluginfile.php/SECRET/5/question/questiontext/1/2/3/a%20b.png">'
        '<a href="https://moodle.invalid/rss/file.php/5/SECRET/mod_forum/1/rss.xml">c</a>'
        '<p data-sesskey="SECRET">d</p><button name="sesskey" value="SECRET">e</button>'
    )

    assert 'SECRET' not in result.html + ''.join(result.file_urls)
    assert 'href="https://moodle.invalid/mod/x/a.php?id=2#b"' in result.html
    assert f'<img src="{PICTURE}">' in result.html


def test_content_for_browsers_without_scripts_stays():
    assert convert('<p>a</p><noscript>b<p>c</p>').html == '<p>a</p>b<p>c</p>'


def test_object_with_a_link_to_its_file_has_only_this_link():
    link = f'<a href="{PICTURE}">a.pdf</a>'

    assert convert(f'<object data="{PICTURE}">{link}</object>').html == link
    assert convert(f'<object data="{PICTURE}" title="a.pdf">too old</object>').html == f'{link}too old'


def test_object_in_a_drawing_does_not_end_the_one_around_it():
    link = '<a href="https://other.invalid/a">A</a>'
    drawing = '<svg><object data="https://other.invalid/b"></object></svg>'

    result = convert(f'<object data="https://other.invalid/a">{drawing}{link}</object>').html

    assert result == f'<svg></svg><a href="https://other.invalid/b">other.invalid/b</a>{link}'


def test_picture_that_has_only_a_set_of_sources_is_shown():
    result = convert(f'<img srcset="{PICTURE} 1x, {PICTURE} 2x" alt="q">')

    assert (result.html, result.file_urls) == (f'<img alt="q" src="{PICTURE}">', [DOWNLOAD])


def test_text_after_a_script_of_the_teacher_stays():
    assert convert('<p>a</p><script>1 < 2; "<p>"</script><p>b</p>').html == '<p>a</p><p>b</p>'


def test_hidden_fields_are_left_out():
    "One of them has the key of the session."
    assert (
        convert('<input type="hidden" value="sesskey=SECRET"><input type="HIDDEN" name="sesskey" value="SECRET">').html
        == ''
    )


def test_links_that_run_a_script_lose_their_target():
    assert 'alert' not in convert('<a href="javascript:alert(1)">x</a><a href=" java&#115;cript:alert(1)">y</a>').html


def test_browser_is_told_to_load_only_pictures_sounds_and_videos():
    page = build_page('<Quiz> & more', '<p>text</p>')

    policy = re.search('Content-Security-Policy" content="([^"]*)"', page)[1]
    sources = {name: set(values) for name, *values in map(str.split, policy.split(';'))}
    websites = {'http:', 'https:'}
    assert sources.pop('img-src') == sources.pop('media-src') == {"'self'", 'file:', 'data:'} | websites
    assert sources == {
        'default-src': {"'none'"},
        'style-src': {"'unsafe-inline'"},
        'base-uri': {"'none'"},
        'form-action': {"'none'"},
    }
    assert page.index('Content-Security-Policy') < page.index('<title>&lt;Quiz&gt; &amp; more</title>')
    assert find_loaded_addresses(page) == ([], [])


def test_picture_with_the_address_before_a_move_is_found():
    old = MoodleURL(use_http=False, domain='old.invalid', path='/')
    text = f'<img src="{PICTURE.replace("moodle.invalid", "old.invalid")}">'

    result = make_offline(text, PageSite(MOODLE, FormerAddresses(MOODLE, [old])), lambda _component: False)

    assert (result.html, result.file_urls) == (f'<img src="{PICTURE}">', [DOWNLOAD])
