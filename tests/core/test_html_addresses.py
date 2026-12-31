"""Addresses are read from an HTML text like a browser reads them."""

import pytest

from moodle_dl.moodle.html_addresses import find_addresses


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('<a href="x?a=1&copy=2&section=3">x</a>', ['x?a=1&copy=2&section=3']),
        ('<a href="x?a=1&amp;copy=2">x</a>', ['x?a=1&copy=2']),
        ('<img src="a&#47;b&auml;.png">', ['a/b\u00e4.png']),
        ('<![CDATA[ x > <img src="a.png">', ['a.png']),
        ('<![unknown[ x > <img src="a.png">', ['a.png']),
        ('<!-- <img src="a.png"> --><img src="b.png">', ['b.png']),
        ('<img src="a.png"', []),
    ],
)
def test_addresses_of_unusual_html(text, expected):
    assert [address.value for address in find_addresses(text)] == expected


def test_position_is_that_of_the_encoded_address():
    text = '<![CDATA[>\n<a href="x?a&amp;b">'

    (address,) = find_addresses(text)

    assert text[address.start : address.end] == 'x?a&amp;b'
