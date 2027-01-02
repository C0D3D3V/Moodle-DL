"A shortcut holds one address on one line, in the format of its system."

import asyncio
import configparser
import logging
import plistlib

import pytest

from moodle_dl.database import StateRecorder
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.downloader.shortcuts import (
    build_shortcut,
    build_text_of_address,
    can_have_shortcut,
    is_shortcut_to,
)
from tests.conftest import load_configured, sync
from tests.core.test_moved_files import (
    MODIFIED,
    fetch_changes,
    files_on_disk,
    resource,
    set_course,
    stored_paths,
    url_activity,
)
from tests.fake_moodle import resource_module

LINK_TYPES = ['url', 'webloc', 'desktop']
ALL_SHORTCUTS = {'write_url_link': True, 'write_webloc_link': True, 'write_desktop_link': True}
LINE_ENDS = ['\n', '\r', '\r\n', '\t', '\x00', '\x0b', '\x0c', '\x1b', '\x1c', '\x7f', '\x85', '\u2028', '\u2029']
ORDINARY_ADDRESSES = [
    'https://example.invalid/a',
    'HTTP://example.invalid:8080/%7Euser/100%/%s/%(url)s?q=a b#part',
    'https://example.invalid/L\u00f6sung/\U0001f600;x=[1]$HOME`\'"',
    'https://example.invalid/' + 'a' * 100_000,
    'ftp://example.invalid/slides.pdf',
    'mailto:teacher@example.invalid?subject=Question',
    'tel:+49-123',
]


def read_address(link_type, text):
    "As a program reads it"
    if link_type == 'webloc':
        return plistlib.loads(text.encode())['URL']
    parser = configparser.RawConfigParser(delimiters='=', comment_prefixes='#')
    parser.read_string(text)
    (section,) = parser.sections()
    address = parser[section]['URL']
    return address.replace('\\\\', '\\') if link_type == 'desktop' else address


@pytest.mark.parametrize('address', ORDINARY_ADDRESSES, ids=lambda address: address[:40])
def test_shortcut_of_an_ordinary_address(address):
    assert can_have_shortcut(address)
    assert build_shortcut('url', address, 'unused') == f'[InternetShortcut]\nURL={address}\n'
    assert build_shortcut('desktop', address, '/home/me/L\u00f6sung 100%') == (
        f'[Desktop Entry]\nEncoding=UTF-8\nName=/home/me/L\u00f6sung 100%\nType=Link\nURL={address}\nIcon=text-html\n'
    )
    assert build_shortcut('webloc', address, 'unused') == (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        f'<plist version="1.0">\n<dict>\n\t<key>URL</key>\n\t<string>{address}</string>\n</dict>\n</plist>\n'
    )


@pytest.mark.parametrize('link_type', LINK_TYPES)
@pytest.mark.parametrize('line_end', LINE_ENDS, ids=ascii)
def test_address_and_name_stay_on_one_line(link_type, line_end):
    ordinary = build_shortcut(link_type, 'https://example.invalid/a', 'Link')

    text = build_shortcut(link_type, f'https://example.invalid/a{line_end}b=c', f'Link{line_end}b=c')

    assert len(text.splitlines()) == len(ordinary.splitlines())
    assert read_address(link_type, text).startswith('https://example.invalid/a%')


@pytest.mark.parametrize('link_type', LINK_TYPES)
def test_signs_with_a_meaning_in_a_format_are_read_back(link_type):
    address = 'https://example.invalid/a\\nb?a=1&b=2&lt;</string><key>x</key>'

    assert read_address(link_type, build_shortcut(link_type, address, 'Link')) == address


def test_address_without_a_scheme_gets_the_one_of_a_browser():
    assert read_address('desktop', build_shortcut('desktop', '//example.invalid/a', 'Link')) == (
        'https://example.invalid/a'
    )


@pytest.mark.parametrize(
    'address',
    [
        'javascript:print()',
        'java\nscript:print()',
        'file:///home/me/a.sh',
        'smb://example.invalid/a',
        'search-ms:query=a',
        'data:text/html,a',
        'C:\\a.exe',
        '\\\\example.invalid\\a',
        'a.exe',
        '#part',
        'x https://example.invalid/',
        'ht\ntps://example.invalid/',
        '',
    ],
)
def test_other_addresses_have_no_shortcut(address):
    assert not can_have_shortcut(address)
    assert len(build_text_of_address(address).splitlines()) == 1


@pytest.mark.parametrize('link_type', LINK_TYPES)
@pytest.mark.parametrize('sign', ['', '&', '\\', *LINE_ENDS], ids=ascii)
def test_shortcuts_of_this_and_older_versions_are_recognised(tmp_path, link_type, sign):
    address = f'https://example.invalid/a{sign}b'
    new_text = build_shortcut(link_type, address, 'Link')
    old_text = build_shortcut(link_type, 'ADDRESS', 'Link').replace('ADDRESS', address)
    path = tmp_path / f'Link.{link_type}'

    for text in (new_text, old_text):
        path.write_text(text, encoding='utf-8', newline='\r\n' if link_type == 'url' else '\n')
        saved_text = path.read_text(encoding='utf-8')
        assert is_shortcut_to(saved_text, link_type, address)
        assert not is_shortcut_to(saved_text, link_type, f'{address}c')
        assert not is_shortcut_to(saved_text, link_type, 'https://example.invalid/')


def label_with_link(href):
    module = resource_module(501, 'Text', '', 'Text', 0, MODIFIED)
    return {**module, 'modname': 'label', 'contents': [], 'description': f'<a href="{href}">Link</a>'}


@pytest.mark.parametrize('line_end', ['%0A', '%0D%0A', '&#10;', '%E2%80%A8'])
def test_link_in_a_text_has_one_line_in_each_shortcut(workdir, fake_moodle, line_end):
    config, opts = load_configured(
        workdir, fake_moodle, download_descriptions=True, download_links_in_descriptions=True, **ALL_SHORTCUTS
    )
    set_course(fake_moodle, Week_1=[label_with_link(f'https://example.invalid/a{line_end}Name=b')])

    sync(config, opts)

    texts = {name.rpartition('.')[2]: text.decode() for name, text in files_on_disk(workdir).items()}
    for link_type in LINK_TYPES:
        assert read_address(link_type, texts[link_type]).startswith('https://example.invalid/a%')
        assert not any(line.startswith('Name=b') for line in texts[link_type].splitlines())


def test_address_that_gets_no_shortcut_is_saved_once_as_a_text(workdir, fake_moodle, caplog):
    config, opts = load_configured(workdir, fake_moodle, **ALL_SHORTCUTS)
    link = url_activity(501, 'Share', 'smb://example.invalid/a')
    set_course(fake_moodle, Week_1=[link, resource(fake_moodle, 502)], Week_2=[])

    with caplog.at_level(logging.INFO):
        sync(config, opts)
        sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/Share.txt': b'smb://example.invalid/a\n', 'Week 1/slides.pdf': b'slides'}
    assert sum('is saved as a text' in message for message in caplog.messages) == 1

    set_course(fake_moodle, Week_1=[], Week_2=[link])
    sync(config, opts)

    assert files_on_disk(workdir)['Week 2/Share.txt'] == b'smb://example.invalid/a\n'


def test_run_without_downloads_knows_the_name_of_the_text(workdir, fake_moodle):
    config, opts = load_configured(workdir, fake_moodle)
    set_course(fake_moodle, Week_1=[url_activity(501, 'Share', 'smb://example.invalid/a')])

    asyncio.run(FakeDownloadService(fetch_changes(config, opts), config, opts, StateRecorder(config, opts)).run())

    assert stored_paths(config, opts) == ['Week 1/Share.txt']
