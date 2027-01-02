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
    extensions_for,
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
    assert all(can_have_shortcut(link_type, address) for link_type in LINK_TYPES)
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


@pytest.mark.parametrize('link_type', LINK_TYPES)
def test_line_ends_around_an_address_are_left_out(link_type):
    text = build_shortcut(link_type, '\n\thttps://example.invalid/a\r\n', 'Link')

    assert read_address(link_type, text) == 'https://example.invalid/a'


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
        'smb://example.invalid',
        'news:example.group',
        'search-ms:query=a',
        'data:text/html,a',
        'C:\\a.exe',
        'a.exe',
        '#part',
        'x https://example.invalid/',
        'ht\ntps://example.invalid/',
        '',
    ],
)
def test_other_addresses_have_no_shortcut(address):
    assert not any(can_have_shortcut(link_type, address) for link_type in LINK_TYPES)
    assert len(build_text_of_address(address).splitlines()) == 1


NETWORK_DRIVES = {
    'smb://nas.example/share/a b.pdf': '//nas.example/share/a%20b.pdf',
    ' file://nas/share/a%20b.PDF ': '//nas/share/a%20b.PDF',
    'SMB://nas/share/': '//nas/share/',
    'file:////nas/share': '//nas/share',
    'file://///nas/share': '//nas/share',
    'smb:\\\\nas\\share': '//nas/share',
    '\\\\192.168.0.7\\c$\\a&b': '//192.168.0.7/c%24/a%26b',
    '\\\\nas\\v1.2\\exe files\\list.exe.pdf': '//nas/v1.2/exe%20files/list.exe.pdf',
}


@pytest.mark.parametrize(('link_type', 'scheme'), [('url', 'file:'), ('webloc', 'smb:'), ('desktop', 'smb:')])
@pytest.mark.parametrize(('address', 'place'), NETWORK_DRIVES.items(), ids=map(ascii, NETWORK_DRIVES))
def test_network_drive_has_the_address_that_the_system_opens(link_type, scheme, address, place):
    text = build_shortcut(link_type, address, 'Link')

    assert can_have_shortcut(link_type, address)
    assert read_address(link_type, text) == f'{scheme}{place}'
    assert len(text.splitlines()) == len(build_shortcut(link_type, 'https://example.invalid/', 'Link').splitlines())
    assert is_shortcut_to(text, link_type, address)


@pytest.mark.parametrize('address', ['file://nas/share/L\u00f6sung.pdf', '\\\\nas\\L\u00f6sungen'])
def test_network_drive_with_an_umlaut_has_a_text_if_windows_should_open_it(address):
    wanted = dict.fromkeys(LINK_TYPES, True)

    assert extensions_for(address, wanted) == ['txt']
    assert extensions_for(address, {**wanted, 'url': False}) == ['webloc', 'desktop']
    assert 'L%C3%B6sung' in build_shortcut('desktop', address, 'Link')


@pytest.mark.parametrize(
    'address',
    [
        'file:///home/me/a.pdf',
        'file:///C:/a.pdf',
        'file://C:/a.pdf',
        'file://c/a.pdf',
        'file://localhost/share/a.pdf',
        'file://127.0.0.1/share/a.pdf',
        'file:a.pdf',
        'C:\\a.pdf',
        '\\\\localhost\\c$\\a.pdf',
        '\\\\.\\pipe\\a',
        '\\\\?\\C:\\a.pdf',
        '\\\\nas@SSL\\share\\a.pdf',
        'smb://nas:445/share/a.pdf',
        'smb://user:secret@nas/share/a.pdf',
        '\\\\nas\\share\\setup.exe',
        '\\\\nas\\share\\setup.EXE. .',
        '\\\\nas\\share\\setup.exe:a.pdf',
        '\\\\nas\\share\\disk.iso',
        '\\\\nas\\share\\100% #1',
        '\\\\nas\\share\nURL=x',
        'file://nas/share/setup%2Eexe',
        'file://nas/share/setup.exe%00.pdf',
        'file://nas/share/L%F6sung.pdf',
        'file://nas/share/book.pdf#page=3',
        'file://nas/share/a.pdf?x=1',
        'file://nas/share/a%5C..%5Cb',
        'smb://nas/share/..',
        'smb://nas/share/start.sh',
        'smb://nas/share/Installer.app/',
        'smb://nas/share/Installer.app/ /',
        'file://nas/share/setup.exe/%20',
        'file://nas/share/setup.exe/\u3000',
    ],
)
def test_other_addresses_of_files_have_no_shortcut(address):
    for link_type in LINK_TYPES:
        assert extensions_for(address, {link_type: True}) == ['txt']
    assert build_text_of_address(address) == f'{address}\n'.replace('\nURL', '%0AURL')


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
    link = url_activity(501, 'Group', 'news:example.group')
    set_course(fake_moodle, Week_1=[link, resource(fake_moodle, 502)], Week_2=[])

    with caplog.at_level(logging.INFO):
        sync(config, opts)
        sync(config, opts)

    assert files_on_disk(workdir) == {'Week 1/Group.txt': b'news:example.group\n', 'Week 1/slides.pdf': b'slides'}
    assert sum('is saved as a text' in message for message in caplog.messages) == 1

    set_course(fake_moodle, Week_1=[], Week_2=[link])
    sync(config, opts)

    assert files_on_disk(workdir)['Week 2/Group.txt'] == b'news:example.group\n'


@pytest.mark.parametrize('address', ['https://example.invalid/a', 'news:example.group'])
@pytest.mark.parametrize('options', [{'write_link': True}, ALL_SHORTCUTS])
def test_run_without_downloads_stores_the_path_of_a_real_run(tmp_path, fake_moodle, address, options):
    set_course(fake_moodle, Week_1=[url_activity(501, 'Link', address)])
    real, without_downloads = tmp_path / 'real', tmp_path / 'without_downloads'
    real.mkdir()
    without_downloads.mkdir()
    real_run = load_configured(real, fake_moodle, **options)
    config, opts = load_configured(without_downloads, fake_moodle, **options)

    sync(*real_run)
    asyncio.run(FakeDownloadService(fetch_changes(config, opts), config, opts, StateRecorder(config, opts)).run())

    assert stored_paths(config, opts) == stored_paths(*real_run)
