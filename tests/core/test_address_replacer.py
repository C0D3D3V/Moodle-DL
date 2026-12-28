"""Only addresses of links and pictures are replaced, all other text stays."""

import html2text
import pytest

from moodle_dl.downloader.address_replacer import replace_addresses_in_html, replace_addresses_in_markdown
from tests.run_time import check_that_work_grows_with_length

OLD = 'https://moodle.invalid/pluginfile.php/1/a/b/x-y.png'


def new_address(address):
    return 'new.png' if address == OLD else None


@pytest.mark.parametrize(
    ('before', 'after'),
    [
        (f'<img src="{OLD}">', '<img src="new.png">'),
        (f"<a\n  class=x HREF = '{OLD}'>x</a>", "<a\n  class=x HREF = 'new.png'>x</a>"),
        (f'<img src={OLD}>', '<img src=new.png>'),
        (
            f'<p>a &lt; b\r\n</p>\r\n<img alt="1 > 0" src="{OLD}"/>',
            '<p>a &lt; b\r\n</p>\r\n<img alt="1 > 0" src="new.png"/>',
        ),
        (
            f'<video poster="{OLD}"><source src="{OLD}"></video>',
            '<video poster="new.png"><source src="new.png"></video>',
        ),
    ],
)
def test_address_in_a_tag_is_replaced(before, after):
    assert replace_addresses_in_html(before, new_address) == after


@pytest.mark.parametrize(
    'text',
    [
        f'<p>Write src="{OLD}" here</p>',
        f'<pre>&lt;img src="{OLD}"&gt;</pre>',
        f'<!-- <img src="{OLD}"> -->',
        f'<script>var html = \'<img src="{OLD}">\';</script>',
        f'<img alt=\'src="{OLD}"\'>',
        f'<img data-src="{OLD}">',
        f'<img src="{OLD}',
        f'<![if x]><!-- <img src="{OLD}">',
        '',
    ],
)
def test_other_html_stays(text):
    assert replace_addresses_in_html(text, new_address) == text


@pytest.mark.parametrize(
    ('before', 'after'),
    [
        (f'![x]({OLD}) and [y]({OLD} "title")', '![x](new.png) and [y](new.png "title")'),
        (f'[![]({OLD})]({OLD})', '[![](new.png)](new.png)'),
        (f'a <{OLD}>', f'a [{OLD}](new.png)'),
        (f'a <{OLD.replace("-", "-" + chr(10))}>', f'a [{OLD}](new.png)'),
        (f'  * one\n    * [y]({OLD})\n', '  * one\n    * [y](new.png)\n'),
        (f'    code [x]({OLD})\n\ntext [y]({OLD})', f'    code [x]({OLD})\n\ntext [y](new.png)'),
    ],
)
def test_address_in_markdown_is_replaced(before, after):
    assert replace_addresses_in_markdown(before, new_address) == after


@pytest.mark.parametrize(
    'text',
    [
        f'<ul><li><p>A</p><ul><li><p>B <img src="{OLD}"></p></li></ul></li></ul>',
        f'<ul><li><p>A</p><ol><li><p>B <img src="{OLD}"></p></li></ol></li></ul>',
        f'<p>A</p><ul><ul><li>B <img src="{OLD}"></li></ul></ul>',
    ],
)
def test_address_in_a_nested_list_from_html2text_is_replaced(text):
    markdown = '\n' + html2text.HTML2Text(bodywidth=0).handle(text)

    assert '\n\n    ' in markdown
    assert replace_addresses_in_markdown(markdown, new_address) == markdown.replace(OLD, 'new.png')


@pytest.mark.parametrize(
    'text',
    [
        f'See `[x]({OLD})`',
        f'Code:\n\n    a\n\n      [x]({OLD})\n    * [y]({OLD})\n',
        f'Text {OLD}',
        f'[{OLD}](x.png)',
        '',
    ],
)
def test_other_markdown_stays(text):
    assert replace_addresses_in_markdown(text, new_address) == text


@pytest.mark.parametrize(
    ('start', 'part', 'end'),
    [
        ('', '<img src= "', ''),
        ('<img src="data:image/png;base64,', 'A', '">'),
        ('', '<!-- ', ''),
        ('<p ', 'a', '>'),
        ('src', ' ', ''),
    ],
    ids=['quotes', 'data', 'comments', 'name', 'spaces'],
)
def test_hostile_html_takes_no_long_time(start, part, end):
    def replace(length):
        text = start + (part * length)[:length] + end
        assert replace_addresses_in_html(text, new_address) == text

    check_that_work_grows_with_length(replace)


@pytest.mark.parametrize(
    ('start', 'part', 'end'),
    [('![x](data:image/png;base64,', 'A', ')'), ('', '](a', ''), ('', '<https://', ''), ('`', '`', '')],
    ids=['data', 'links', 'automatic links', 'code'],
)
def test_hostile_markdown_takes_no_long_time(start, part, end):
    def replace(length):
        text = start + (part * length)[:length] + end
        assert replace_addresses_in_markdown(text, new_address) == text

    check_that_work_grows_with_length(replace)
