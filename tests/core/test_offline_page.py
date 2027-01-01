"""A saved page contacts no server by itself, whatever a teacher or Moodle put into it."""

import pytest

from moodle_dl.moodle.former_addresses import FormerAddresses
from moodle_dl.moodle.offline_page import PageSite, build_page, make_offline
from moodle_dl.types import MoodleURL
from tests.saved_pages import find_loaded_addresses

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
    ],
)
def test_nothing_is_loaded_from_outside(text):
    result = convert(text)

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


def test_text_and_harmless_tags_stay_unchanged():
    text = (
        '<p class="a" style="color: red">1 &lt; 2 &amp; &#8364; <b>x</b><br/></p>\n'
        '<svg viewBox="0 0 1 1"><rect fill="url(#a)"/></svg><img src="data:image/png;base64,AAAA" alt="">'
        '<a href="https://example.invalid/?a=1&amp;b=2">link</a><input type="text" value="a &quot;b&quot;" readonly>'
    )

    assert convert(text).html == text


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
    assert 'http' not in policy
    assert page.index('Content-Security-Policy') < page.index('<title>&lt;Quiz&gt; &amp; more</title>')
    assert find_loaded_addresses(page) == []


def test_picture_with_the_address_before_a_move_is_found():
    old = MoodleURL(use_http=False, domain='old.invalid', path='/')
    text = f'<img src="{PICTURE.replace("moodle.invalid", "old.invalid")}">'

    result = make_offline(text, PageSite(MOODLE, FormerAddresses(MOODLE, [old])), lambda _component: False)

    assert (result.html, result.file_urls) == (f'<img src="{PICTURE}">', [DOWNLOAD])
