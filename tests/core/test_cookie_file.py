"""Cookies.txt is edited by hand: what can not be read costs as little as possible."""

import json
import os
from http.cookiejar import Cookie

import pytest

from moodle_dl.censoring import censor
from moodle_dl.utils import MoodleDLCookieJar
from tests.conftest import load_configured, sync
from tests.fake_moodle import resource_module, section

HEADER = '# Netscape HTTP Cookie File\n'
COOKIE = 'example.org\tFALSE\t/\tTRUE\t2147483647\tSession\tfake-session-value\n'
UNREADABLE_FILES = {
    'json': json.dumps([{'name': 'Session', 'value': 'fake-session-value'}]).encode(),
    'no header': COOKIE.encode(),
    'not utf-8': (HEADER + COOKIE).encode() + b'\xff\n',
}


@pytest.fixture
def notes(fake_moodle, workdir):
    url = fake_moodle.add_file('77/mod_resource/content/3/notes.pdf', b'%PDF')
    module = resource_module(601, 'Notes', url, 'notes.pdf', 4, 1_700_000_000)
    fake_moodle.add_course(202, 'Analysis I', [section(21, 'Notes', [module])])
    return workdir / 'Analysis I' / 'Notes' / 'notes.pdf'


@pytest.mark.parametrize('with_cookies', [False, True])
@pytest.mark.parametrize('content', UNREADABLE_FILES.values(), ids=UNREADABLE_FILES.keys())
def test_an_unreadable_cookie_file_costs_no_normal_download(fake_moodle, workdir, notes, caplog, content, with_cookies):
    (workdir / 'Cookies.txt').write_bytes(content)

    _, failed = sync(*load_configured(workdir, fake_moodle, download_also_with_cookie=with_cookies))

    assert failed == []
    assert notes.read_bytes() == b'%PDF'
    assert (workdir / 'Cookies.txt').read_bytes() == content
    assert 'Cookies.txt can not be read' in caplog.text
    assert 'fake-session-value' not in caplog.text


@pytest.mark.parametrize('with_cookies', [False, True])
def test_a_cookie_file_with_a_byte_order_mark_works(fake_moodle, workdir, notes, caplog, with_cookies):
    (workdir / 'Cookies.txt').write_text(HEADER + COOKIE, encoding='utf-8-sig')
    config, opts = load_configured(workdir, fake_moodle, download_also_with_cookie=with_cookies)

    _, failed = sync(config, opts)

    assert failed == []
    assert notes.is_file()
    assert COOKIE in config.load_cookies_text()
    assert 'can not be read' not in caplog.text


def test_a_broken_line_that_looks_like_json_costs_only_itself():
    assert MoodleDLCookieJar.clean_text(HEADER + '"note\n' + COOKIE) == HEADER + COOKIE


def test_flags_are_read_in_any_case():
    line = COOKIE.replace('FALSE', 'false').replace('TRUE', 'true ')

    assert MoodleDLCookieJar.clean_text(HEADER + line) == HEADER + COOKIE


def test_values_of_the_cookie_file_are_censored_in_logs(workdir, fake_moodle):
    (workdir / 'Cookies.txt').write_text(HEADER + COOKIE, encoding='utf-8')

    load_configured(workdir, fake_moodle)[0].load_cookies_text()

    assert censor('Request with fake-session-value') == 'Request with [censored]'


def jar_with(path, value: str) -> MoodleDLCookieJar:
    jar = MoodleDLCookieJar(path)
    jar.set_cookie(
        Cookie(
            0, 'Session', value, None, False, 'example.org', False, False, '/', True, False, 0, False, None, None, {}
        )
    )
    return jar


def test_cookies_that_can_not_be_saved_leave_the_old_file(tmp_path):
    path = tmp_path / 'Cookies.txt'
    path.write_text(HEADER + COOKIE, encoding='utf-8')

    with pytest.raises(UnicodeEncodeError):
        jar_with(path, '\ud800').save(ignore_discard=True, ignore_expires=True)

    assert path.read_text(encoding='utf-8') == HEADER + COOKIE


@pytest.mark.skipif(os.name == 'nt', reason='Windows has other rights')
def test_nobody_else_can_read_a_new_cookie_file(tmp_path):
    path = tmp_path / 'Cookies.txt'

    jar_with(path, 'x').save(ignore_discard=True, ignore_expires=True)

    assert path.stat().st_mode & 0o777 == 0o600
