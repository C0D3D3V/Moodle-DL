"Which addresses belong to a Moodle that has moved, and how they are written at the new one."

import pytest

from moodle_dl.moodle.former_addresses import AddressChange, FormerAddresses
from moodle_dl.moodle.hosts import parse_site

OLD, NEW = 'https://uni.example/moodle/', 'https://learn.example/'


def change(old=OLD, new=NEW):
    return AddressChange(parse_site(old), parse_site(new))


@pytest.mark.parametrize(
    ('old', 'new', 'address', 'expected'),
    [
        (OLD, NEW, 'https://uni.example/moodle', 'https://learn.example'),
        (OLD, NEW, 'https://WWW.uni.example:443/moodle/mod/x.php?id=1#a', 'https://learn.example/mod/x.php?id=1#a'),
        # A text can have both schemes.
        (OLD, NEW, 'http://uni.example/moodle/mod/x.php', 'http://learn.example/mod/x.php'),
        ('http://uni.example/', NEW, 'http://uni.example/mod/x.php', 'https://learn.example/mod/x.php'),
        (
            'http://uni.example/',
            'https://uni.example/',
            'http://uni.example/mod/x.php',
            'https://uni.example/mod/x.php',
        ),
        # One lies in a folder of the other.
        ('https://uni.example/', OLD, 'https://uni.example/mod/x.php', 'https://uni.example/moodle/mod/x.php'),
        ('https://uni.example/', OLD, 'https://uni.example/moodle/mod/x.php', 'https://uni.example/moodle/mod/x.php'),
        (OLD, 'https://uni.example/', 'https://uni.example/moodle/mod/x.php', 'https://uni.example/mod/x.php'),
        ('https://uni.example:8443/', NEW, 'https://uni.example:8443/mod/x.php', 'https://learn.example/mod/x.php'),
        (
            'https://m\u00fcller.example/',
            NEW,
            'https://xn--mller-kva.example/mod/x.php',
            'https://learn.example/mod/x.php',
        ),
        ('https://[::1]/', NEW, 'https://[::1]/mod/x.php', 'https://learn.example/mod/x.php'),
    ],
)
def test_an_address_of_the_old_moodle_gets_the_new_one(old, new, address, expected):
    assert change(old, new).apply_to(address) == expected


@pytest.mark.parametrize(
    'address',
    [
        '',
        'x',
        'https://uni.example/other/mod/x.php',
        'https://uni.example/moodle2/mod/x.php',
        'https://uni.example/moodle/blog-of-somebody',
        'https://uni.example.evil/moodle/mod/x.php',
        'https://uni.example:8443/moodle/mod/x.php',
        'https://uni.example@evil.example/moodle/mod/x.php',
        'https://files.uni.example/moodle/mod/x.php',
        'https://share.example/?url=https://uni.example/moodle/mod/x.php',
        'ftp://uni.example/moodle/mod/x.php',
        'https://[',
    ],
)
def test_every_other_address_stays(address):
    assert change().apply_to(address) == address


@pytest.mark.parametrize('old', ['https://[/', 'https:///', 'x', '', 'https://uni.example:x/'])
def test_a_damaged_former_address_changes_nothing(old):
    former = FormerAddresses(parse_site(NEW), [parse_site(old)])

    assert former.to_present_address('https://other.example/mod/x.php') == 'https://other.example/mod/x.php'
    list(former.texts_before(f'See {NEW}mod/x.php'))


def test_the_present_address_is_no_former_one():
    assert not FormerAddresses(parse_site(NEW), [parse_site(NEW)])
