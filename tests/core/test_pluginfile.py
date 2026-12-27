"""A file of Moodle is recognised by its address."""

import pytest

from moodle_dl.moodle.pluginfile import PluginFile, build_download_url, parse_pluginfile_url


@pytest.mark.parametrize(
    'url',
    [
        'https://moodle.invalid/m/webservice/pluginfile.php/42/mod_page/content/7/a%20b.png?forcedownload=1',
        'http://Moodle.invalid/m/pluginfile.php/42/mod_page/content/0/a%20b.png#x',
        'https://moodle.invalid/m/pluginfile.php?file=%2F42%2Fmod_page%2Fcontent%2F3%2Fa%20b.png',
        'https://moodle.invalid/m/tokenpluginfile.php/0a1b2c/42/mod_page/content/3/a%20b.png',
        'https://moodle.invalid/m/tokenpluginfile.php?token=0a1b2c&file=%2F42%2Fmod_page%2Fcontent%2F3%2Fa%20b.png',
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


@pytest.mark.parametrize(
    ('address', 'expected'),
    [
        ('pluginfile.php/17/mod_label/intro/a%20b.png?preview=thumb', '/17/mod_label/intro/a%20b.png'),
        ('tokenpluginfile.php/0a1b2c/17/mod_label/intro/a.png', '/17/mod_label/intro/a.png'),
        ('pluginfile.php?file=/17/mod_label/intro/a%20b.png', '?file=%2F17%2Fmod_label%2Fintro%2Fa+b.png'),
        ('pluginfile.php/17/mod_label/intro/100%2525.png', '/17/mod_label/intro/100%2525.png'),
    ],
)
def test_download_address_accepts_the_token(address, expected):
    site = 'https://moodle.invalid/m/'

    assert build_download_url(site, site + address) == f'{site}webservice/pluginfile.php{expected}'


@pytest.mark.parametrize('path', ['../../other/a/b/c.png', '17/mod_label/%2e%2e/a.png', '17/mod_label/intro/..'])
def test_address_that_leads_out_of_the_script_is_no_file(path):
    site = 'https://moodle.invalid/m/'

    assert build_download_url(site, f'{site}pluginfile.php/{path}') is None
