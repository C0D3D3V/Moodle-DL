"""A file of Moodle is recognised by its address."""

import pytest

from moodle_dl.moodle.pluginfile import PluginFile, build_download_url, parse_pluginfile_url
from moodle_dl.types import MoodleURL

MOODLE = MoodleURL(use_http=False, domain='moodle.invalid', path='/m/')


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


def test_revision_of_a_package_belongs_to_the_file_and_to_its_download():
    first, second = (f'{MOODLE.url_base}pluginfile.php/42/mod_imscp/content/{revision}/a.html' for revision in (1, 2))

    assert parse_pluginfile_url(first) != parse_pluginfile_url(second)
    assert parse_pluginfile_url(second).is_at_least_as_new_as(parse_pluginfile_url(first))
    assert not parse_pluginfile_url(first).is_at_least_as_new_as(parse_pluginfile_url(second))
    assert build_download_url(MOODLE, second).endswith('/webservice/pluginfile.php/42/mod_imscp/content/2/a.html')


@pytest.mark.parametrize('revision', ['x', '-1', '9' * 5000])
def test_odd_revision_stands_only_for_itself(revision):
    odd, normal = (
        parse_pluginfile_url(f'{MOODLE.url_base}pluginfile.php/42/mod_imscp/content/{number}/a.html')
        for number in (revision, 1)
    )

    assert odd.is_at_least_as_new_as(odd)
    assert not odd.is_at_least_as_new_as(normal)
    assert not normal.is_at_least_as_new_as(odd)


def test_the_number_in_other_file_areas_belongs_to_the_file():
    first, second = (f'https://moodle.invalid/pluginfile.php/33/mod_forum/post/{post}/a.png' for post in (3, 4))

    assert parse_pluginfile_url(first) != parse_pluginfile_url(second)


@pytest.mark.parametrize(
    ('address', 'expected'),
    [
        ('pluginfile.php/17/mod_label/intro/a%20b.png?preview=thumb', '/17/mod_label/intro/a%20b.png'),
        ('tokenpluginfile.php/0a1b2c/17/mod_label/intro/a.png', '/17/mod_label/intro/a.png'),
        ('pluginfile.php?file=/17/mod_label/intro/a%20b.png', '?file=%2F17%2Fmod_label%2Fintro%2Fa+b.png'),
        ('pluginfile.php/17/mod_label/intro/solution.php', '/17/mod_label/intro/solution.php'),
        ('pluginfile.php/17/mod_label/intro/100%2525.png', '/17/mod_label/intro/100%2525.png'),
    ],
)
def test_download_address_accepts_the_token(address, expected):
    download_url = build_download_url(MOODLE, MOODLE.url_base + address)

    assert download_url == f'{MOODLE.url_base}webservice/pluginfile.php{expected}'


@pytest.mark.parametrize('path', ['../../other/a/b/c.png', '17/mod_label/%2e%2e/a.png', '17/mod_label/intro/..'])
def test_address_that_leads_out_of_the_script_is_no_file(path):
    assert build_download_url(MOODLE, f'{MOODLE.url_base}pluginfile.php/{path}') is None


@pytest.mark.parametrize('folder', ['/', '/m/'])
def test_file_of_another_moodle_on_the_same_host_does_not_belong_to_the_site(folder):
    moodle_url = MoodleURL(use_http=False, domain='moodle.invalid', path=folder)
    path = 'pluginfile.php/17/course/section/2/plan.png'

    assert build_download_url(moodle_url, f'{moodle_url.url_base}archive2023/{path}') is None
    assert build_download_url(moodle_url, f'https://moodle.invalid/other/{path}') is None
    assert build_download_url(moodle_url, f'{moodle_url.url_base}{path}') is not None
