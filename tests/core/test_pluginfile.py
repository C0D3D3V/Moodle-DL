"""A file of Moodle is recognised by its address."""

import pytest

from moodle_dl.moodle.pluginfile import PluginFile, parse_pluginfile_url


@pytest.mark.parametrize(
    'url',
    [
        'https://moodle.invalid/m/webservice/pluginfile.php/42/mod_page/content/7/a%20b.png?forcedownload=1',
        'http://Moodle.invalid/m/pluginfile.php/42/mod_page/content/0/a%20b.png#x',
        'https://moodle.invalid/m/pluginfile.php?file=%2F42%2Fmod_page%2Fcontent%2F3%2Fa%20b.png',
    ],
)
def test_all_addresses_of_one_file_are_equal(url):
    assert parse_pluginfile_url(url) == PluginFile('moodle.invalid/m', '42/mod_page/content/0/a b.png')


@pytest.mark.parametrize(
    'url',
    [
        '',
        'a.png',
        'http://[broken/pluginfile.php/1/a/b/c',
        'https://moodle.invalid/pluginfile.php',
        'https://moodle.invalid/pluginfile.php/42/mod_page',
        'https://moodle.invalid/h5p/embed.php?url=https://moodle.invalid/pluginfile.php/1/a/b/c.h5p',
    ],
)
def test_other_addresses_belong_to_no_file(url):
    assert parse_pluginfile_url(url) is None


def test_the_number_in_other_file_areas_belongs_to_the_file():
    first, second = (f'https://moodle.invalid/pluginfile.php/33/mod_forum/post/{post}/a.png' for post in (3, 4))

    assert parse_pluginfile_url(first) != parse_pluginfile_url(second)
