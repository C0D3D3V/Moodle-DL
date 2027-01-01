"""The list of chapters that books and IMS content packages have in common."""

import json
from urllib.parse import quote

import pytest

from moodle_dl.moodle.answer_fields import MalformedAnswerError
from moodle_dl.moodle.contents_list import build_contents_list, parse_contents_list
from tests.conftest import load_configured, sync
from tests.fake_moodle import section

STRUCTURE = [
    {
        'title': 'Sets & "maps"',
        'href': '1/index.html',
        'level': 0,
        'hidden': '0',
        'subitems': [{'title': 'Relations', 'href': '2/index.html', 'level': 1, 'hidden': '0', 'subitems': []}],
    },
    {'title': 'Groups', 'href': '3/index.html', 'level': 0, 'hidden': '0', 'subitems': []},
]
LIST_IN_SAVED_BOOKS = """<ol>
<li><a title="Sets &amp; &quot;maps&quot;" href="1/index.html">Sets &amp; &quot;maps&quot;</a></li>
<ol>
<li><a title="Relations" href="2/index.html">Relations</a></li>
</ol><li><a title="Groups" href="3/index.html">Groups</a></li>
</ol>"""


# What Moodle sends for a subchapter without a visible main chapter before it
SUBCHAPTER_ALONE = [{'subitems': [{'title': 'Relations', 'href': '2/index.html', 'subitems': []}]}]
SUBCHAPTER_ALONE_IN_SAVED_BOOKS = """<ol>
<li><a title="untitled" href="%23failed">untitled</a></li>
<ol>
<li><a title="Relations" href="2/index.html">Relations</a></li>
</ol></ol>"""


@pytest.mark.parametrize(
    ('chapters', 'expected_list'),
    [(STRUCTURE, LIST_IN_SAVED_BOOKS), (SUBCHAPTER_ALONE, SUBCHAPTER_ALONE_IN_SAVED_BOOKS)],
    ids=['chapters', 'subchapter alone'],
)
def test_list_is_the_one_in_saved_books(fake_moodle, workdir, chapters, expected_list):
    configured = load_configured(workdir, fake_moodle, download_books=True)
    structure = {'type': 'content', 'filename': 'structure', 'filepath': '/', 'content': json.dumps(chapters)}
    book = {'id': 700, 'instance': 1, 'name': 'Book', 'modname': 'book', 'contents': [structure]}
    fake_moodle.add_course(101, 'Linear Algebra', [section(11, 'Week 1', [book])])
    fake_moodle.ws['mod_book_get_books_by_courses'] = {
        'books': [{'id': 1, 'course': 101, 'coursemodule': 700, 'name': 'Book', 'intro': ''}]
    }
    sync(*configured)
    (saved_page,) = workdir.rglob('Table of Contents.html')

    assert expected_list in saved_page.read_text(encoding='utf-8')


def test_nested_list_is_inside_the_entry_it_belongs_to():
    entries = parse_contents_list(json.dumps(STRUCTURE))

    assert build_contents_list(entries, lambda href: None if href.startswith('1') else href) == (
        '<ol>\n<li>Sets &amp; &quot;maps&quot;\n<ol>\n<li><a href="2/index.html">Relations</a></li>\n</ol></li>\n'
        '<li><a href="3/index.html">Groups</a></li>\n</ol>'
    )


def test_chapter_without_a_title_looks_as_in_saved_books():
    entries = parse_contents_list('[{"title": "", "href": "1/a b.html", "subitems": []}]')

    page = build_contents_list(entries, quote, as_in_saved_books=True)

    assert page == '<ol>\n<li><a title="" href="1/a%20b.html"></a></li>\n</ol>'


@pytest.mark.parametrize(
    'structure',
    [None, 5, '', '[[', '[' * 100_000, 'null', 'false', '{}', '[null, 7]', '[{"title": 5}]', '[{"subitems": null}]'],
)
def test_unreadable_table_of_contents_is_an_error(structure):
    with pytest.raises(MalformedAnswerError):
        parse_contents_list(structure)
