"""A message shows the text that the teacher wrote, without the markup and without a change to anything else."""

import html
import random

import pytest

from moodle_dl.downloader.task import convert_description_to_markdown
from moodle_dl.notifications import readable_text
from moodle_dl.notifications.readable_text import LONGEST_TEXT, html_to_text, markdown_to_text, read_text
from tests.run_time import check_that_work_grows_with_length

CODE = 'def f(a, **kw):\n    x[0](a)\n    print("__name__")\n\n    return a**2 * b_[1]  # (c)'
YAML = '- name: x_\n  image: _y_\n    * z'

# HTML of a teacher, and the text in a message
TEXTS = [
    # Formulas
    ('Zeige x**2 + y**2 = z**2', 'Zeige x**2 + y**2 = z**2'),
    ('Rechne 3**4 oder 2**5', 'Rechne 3**4 oder 2**5'),
    (
        r'$x_1 + y_{2}$ und \(a_i\) und \[b^*\] $$\sum_{i=0}^n x_i * y_i \\ z$$ \alpha \_ \* \{1\}',
        r'$x_1 + y_{2}$ und \(a_i\) und \[b^*\] $$\sum_{i=0}^n x_i * y_i \\ z$$ \alpha \_ \* \{1\}',
    ),
    ('5 &lt; 6 &amp; 6 &gt; 5, a * b * c, 1 - 2 + 3 # 4 | 5', '5 < 6 & 6 > 5, a * b * c, 1 - 2 + 3 # 4 | 5'),
    # Code and names
    ('f[i](x) and M[0](t.u)', 'f[i](x) and M[0](t.u)'),
    ('[&amp;](int x) { return x; }', '[&](int x) { return x; }'),
    ('__init__, __name__ and f(**a, **b), snake_case_name', '__init__, __name__ and f(**a, **b), snake_case_name'),
    (f'<pre>{CODE}</pre>', CODE),
    (f'<p>Code:</p><pre>{CODE}</pre><p>Ende</p>', f'Code:\n\n{CODE}\n\nEnde'),
    (f'<p>YAML:</p><pre>{YAML}</pre>', f'YAML:\n\n{YAML}'),
    ('Use <code>a**b**</code> or <code>[x](y.z)</code>.', 'Use `a**b**` or `[x](y.z)`.'),
    ("``Zitat'' und ``noch eins''", "``Zitat'' und ``noch eins''"),
    # Addresses
    ('https://a.invalid/_x_/__init__.py', 'https://a.invalid/_x_/__init__.py'),
    ('https://a.invalid/`x`/`y` und `z`', 'https://a.invalid/`x`/`y` und `z`'),
    ('https://a.invalid/(_x_)-_y_/z', 'https://a.invalid/(_x_)-_y_/z'),
    ('<a href="https://a.invalid/x_(y)">Blatt [1]</a>', 'Blatt [1] (https://a.invalid/x_(y))'),
    ('<a href="https://a.invalid/_a_">https://a.invalid/_a_</a>', 'https://a.invalid/_a_'),
    ('<a href="https://a.invalid/a b" title="t">z</a>', 'z (https://a.invalid/a%20b)'),
    ('<a href="mailto:a@b.invalid">Anna</a>', 'Anna (a@b.invalid)'),
    ('<a href="../notes%20a.pdf">notes</a> <img src="a.png" alt="Bild">', 'notes Bild'),
    ('<a href="https://a.invalid"><b>fett</b> und <code>c_d_</code></a>', 'fett und `c_d_` (https://a.invalid)'),
    # Bold and italic words
    (
        '<b>Achtung:</b> <i>Montag</i>, <b>12 Uhr</b>, (<b>x</b>) <b><i>beides</i></b>; <u>u</u>!',
        'Achtung: Montag, 12 Uhr, (x) beides; u!',
    ),
    ('"<b>Zitat</b>" <strong>eins</strong><strong>zwei</strong>', '"Zitat" einszwei'),
    ('<b>https://a.invalid/x</b> und <b>a**b</b>', 'https://a.invalid/x und a**b'),
    ('<strong>Klausur<br>Montag, 12.3.</strong> <i>a<br><br>b</i> c', 'Klausur\nMontag, 12.3. a\n\nb c'),
    ('<a href="https://a.invalid/x">Zeile<br>zwei</a>', 'Zeile\nzwei (https://a.invalid/x)'),
    ('<a href="HTTPS://a.invalid">Seite</a>', 'Seite (HTTPS://a.invalid)'),
    # Everything else
    (
        '\U0001f600 Grüße für \U0001f468\u200d\U0001f469\u200d\U0001f467 über Öl',
        '\U0001f600 Grüße für \U0001f468\u200d\U0001f469\u200d\U0001f467 über Öl',
    ),
    ('<p>Eins<br>* 4<br>- 5<br>1. x</p><p>2. y</p>', 'Eins\n* 4\n- 5\n1. x\n\n2. y'),
    (
        '<ul><li>eins</li><li>zwei<ul><li>drei</li></ul></li></ul><p>x</p><ol><li>a</li><li>b</li></ol>',
        '- eins\n  - zwei\n    - drei\n\nx\n\n  1. a\n  2. b',
    ),
    ('<h2>1. Teil</h2><p>x</p><hr><p>y # z</p>', '1. Teil\n\nx\n\ny # z'),
    (
        '<table><tr><th>Tag</th><th>Raum</th></tr><tr><td><b>Mo</b></td><td>a||b</td></tr>'
        '<tr><td>Di</td><td></td></tr></table><p>Ende</p>',
        'Tag | Raum\nMo | a||b\nDi\n\nEnde',
    ),
    ('<style>p{}</style><script>alert(1)</script><p>Eins</p>', 'Eins'),
    ('', ''),
]


@pytest.mark.parametrize(('source', 'text'), TEXTS)
def test_a_page_and_a_saved_description_read_like_the_original(source, text):
    assert html_to_text(source) == (text, False)
    assert markdown_to_text(convert_description_to_markdown(source)) == text


def test_the_lines_of_a_saved_description_are_joined_again():
    text = 'Das ist ein langer Satz mit 3 * 4 * 5 * 6 * 7 * 8 * 9 = x # 5 > 3 - 4 - 5 + 6 1. Mai und x**2 + y**2. ' * 5
    markdown = convert_description_to_markdown(f'<p>{text}<b>{text}</b></p>')

    assert len(markdown.splitlines()) > 10
    assert markdown_to_text(markdown) == (text + text).strip()


@pytest.mark.parametrize('shift', range(78))
def test_a_line_that_was_broken_after_a_hyphen(shift):
    text = (
        f'{"x" * shift} Die Online-Klausur zur Donau-Dampf-Schifffahrt hat Vor- und Nachteile, An- bzw. Abreise und'
        ' Ein- oder Ausgabe ist up-to-date in Peer-to-Peer-Netzen, der Raum ist https://meet.invalid/abc-defg-hij-und-mehr'
        ' und der Befehl heisst moodle-dl --all-files - wie immer - am 12-13 Mai fuer E-Mail-Adressen'
    ).strip()

    assert markdown_to_text(convert_description_to_markdown(f'<p>{text}</p>')) == text


def test_signs_between_words_never_change():
    words = (
        r'x**2 __init__ a_b f[i](x) $a_1$ \(x\) {y_1} M[0](t) a*b c++ a/b.c `c` [b] * - # > | + _ ** ~ & < ! \\ 1.'
        ' 2) (a) "z" über \U0001f600 https://a.invalid/_x_ word word word'
    ).split()
    chosen = random.Random(3)
    for _ in range(1000):
        text = ' '.join(['Start', *chosen.choices(words, k=30)])

        assert html_to_text(html.escape(text)) == (text, False)
        assert markdown_to_text(convert_description_to_markdown(html.escape(text))) == text


def test_what_a_saved_description_does_not_say_clearly_keeps_its_signs():
    assert markdown_to_text(convert_description_to_markdown('Mon<b>tag</b>')) == 'Mon**tag**'


@pytest.mark.parametrize('step', range(1, 60))
def test_a_page_reads_the_same_wherever_it_is_cut_into_steps(monkeypatch, step):
    page = '<p><b>Abgabe bis</b> Mon<b>tag</b> <i>im Sekretariat</i> &amp; <em>on<b>line</b></em>, 1. Mai</p>' * 3
    page += '<ul><li>ein <a href="https://a.invalid/b_c">Blatt &lt;1&gt;</a></li></ul><pre>if x:\n    y = 1</pre>'
    page += r'<p>Formel \(a_1 + b\) und \[c\] <del>alt</del></p>'
    page += '<table><tr><td>Montag</td><td>B12</td></tr></table>'
    whole = html_to_text(page)

    monkeypatch.setattr(readable_text, '_CHARACTERS_PER_STEP', step)

    assert html_to_text(page) == whole
    assert whole[0].count('Abgabe bis Montag im Sekretariat & online, 1. Mai') == 3
    assert r'Formel \(a_1 + b\) und \[c\] ~~alt~~' in whole[0]


@pytest.mark.parametrize(
    'part',
    [
        '[a](',
        '![a](',
        '[',
        '\\[',
        '[a]',
        '[[a]',
        '**a ',
        '**',
        '_a ',
        '_a',
        'a_ ',
        'a ',
        'a\n',
        '\n',
        '#',
        '*',
        '---|\n',
    ]
    + ['a|b\n', '<', '[a](b "', '`', '`a', 'https://', 'https://.', '    a\n\n', '**a** ,', '[a](https://b.c) ', '| '],
)
def test_the_work_grows_with_the_length_of_odd_markdown(part):
    check_that_work_grows_with_length(lambda length: markdown_to_text((part * length)[:length]))


@pytest.mark.parametrize(
    'part',
    [
        '<blockquote>x',
        '<b>a</b>, ',
        '<li>x',
        '<table><tr><td>x',
        '<!-- ',
        '<a ',
        '</',
        '&',
        '<!-- --!>',
        '<![CDATA[ >',
        '<![if x> ',
        '<a b="',
        '<a href="x">y',
        '\n',
        '\n ',
    ],
)
def test_the_work_grows_with_the_length_of_an_odd_page(part):
    check_that_work_grows_with_length(lambda length: html_to_text((part * length)[:length]))


@pytest.mark.parametrize('part', ['<!-- ', '<!-- --!>', '<a ', '<a b="', '</', '<![CDATA[ >', '<![if x> '])
def test_the_work_grows_with_the_length_of_an_odd_description(part):
    check_that_work_grows_with_length(lambda length: convert_description_to_markdown((part * length)[:length]))


@pytest.mark.parametrize(
    ('page', 'text'),
    [
        ('Raum 3 <a href="https://a.inv', 'Raum 3'),
        ('Raum 3 </b', 'Raum 3'),
        ('Raum 3 <!-- <p>alt</p>', 'Raum 3'),
        ('Raum 3 <![CDATA[ x > y', 'Raum 3'),
        ('Raum <!-- a --!>3', 'Raum 3'),
        ('Raum <!-->3', 'Raum 3'),
        ('Raum <!--->3', 'Raum 3'),
        ('Raum <![if !supportLists]>3<![endif]>', 'Raum 3'),
        ('Raum <![unknown[x]>3', 'Raum 3'),
        ('<script>x = "<!--"</script>Raum 3', 'Raum 3'),
        ('<script>x = "<![CDATA["</script>Raum 3', 'Raum 3'),
        ('Raum <3 und 1 < 2 <', 'Raum <3 und 1 < 2 <'),
    ],
)
def test_every_python_reads_unfinished_markup_in_the_same_way(page, text):
    assert html_to_text(page) == (text, False)
    assert markdown_to_text(convert_description_to_markdown(page)) == text


@pytest.mark.parametrize('part', ['<blockquote>x', '<ul><li>x', '&'])
def test_no_page_becomes_much_longer(part):
    text, _is_cut = html_to_text((part * LONGEST_TEXT)[:LONGEST_TEXT])

    assert len(text) <= LONGEST_TEXT


@pytest.mark.parametrize(
    ('page', 'text', 'is_cut'),
    [
        ('<p>Exam on Monday</p>', 'Exam on Monday', False),
        # A pasted picture
        (f'<img src="data:image/png;base64,{"iVBOR/w0=" * 50_000}"><p>Exam on Monday</p>', 'Exam on Monday', False),
        (
            '<p>So beginnt data:image/png;base64, und dann folgt der Inhalt des Bildes in Base64 ohne ein Ende</p>',
            'So beginnt data:image/png;base64, und dann folgt der Inhalt des Bildes in Base64 ohne ein Ende',
            False,
        ),
        (f'<style>{"p{}" * LONGEST_TEXT}</style><p>Exam on Monday</p>', '', True),
        ('<blockquote>x' * 5000, None, True),
        ('<p>&nbsp;x</p>' * 20_000, None, True),
    ],
)
def test_a_page_says_whether_something_is_missing(tmp_path, page, text, is_cut):
    path = tmp_path / 'page.html'
    path.write_text(page, encoding='utf-8')

    result = read_text(str(path), is_html=True)

    assert result[1] == is_cut
    assert text is None or result[0] == text
