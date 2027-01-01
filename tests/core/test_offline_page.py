"""A saved page contacts no server by itself, whatever a teacher or Moodle put into it."""

import pytest

from moodle_dl.moodle.former_addresses import FormerAddresses
from moodle_dl.moodle.offline_page import PageSite, build_page, make_offline
from moodle_dl.types import MoodleURL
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
    ],
)
def test_nothing_is_loaded_from_outside(text):
    "The policy of the page is not needed for it."
    result = convert(text)

    assert_every_browser_finds_the_same_tags(result.html)
    assert {
        address for address in find_loaded_addresses(result.html) if 'evil' in address or 'theme' in address
    } == set()
    assert 'view.php' not in ' '.join(find_loaded_addresses(result.html))


def test_what_another_server_shows_becomes_a_link():
    result = convert(
        '<img src="https://other.invalid/a.png" alt="A &lt;graph&gt;"><iframe src="https://video.invalid/1"></iframe>'
        '<video controls><source src="https://other.invalid/a.mp4">old browser</video>'
    )

    assert '<a href="https://other.invalid/a.png">A &lt;graph&gt;</a>' in result.html
    assert '<a href="https://video.invalid/1">video.invalid/1</a>' in result.html
    assert result.html.endswith('</video><a href="https://other.invalid/a.mp4">other.invalid/a.mp4</a>')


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


def test_browser_is_told_to_load_nothing_from_outside():
    page = build_page('<Quiz> & more', '<p>text</p>')

    policy = page[page.index('Content-Security-Policy') : page.index('<title>')]
    assert "default-src 'none'" in policy
    assert 'https:' not in policy
    assert page.index('Content-Security-Policy') < page.index('<title>&lt;Quiz&gt; &amp; more</title>')
    assert find_loaded_addresses(page) == []


def test_picture_with_the_address_before_a_move_is_found():
    old = MoodleURL(use_http=False, domain='old.invalid', path='/')
    text = f'<img src="{PICTURE.replace("moodle.invalid", "old.invalid")}">'

    result = make_offline(text, PageSite(MOODLE, FormerAddresses(MOODLE, [old])), lambda _component: False)

    assert (result.html, result.file_urls) == (f'<img src="{PICTURE}">', [DOWNLOAD])
