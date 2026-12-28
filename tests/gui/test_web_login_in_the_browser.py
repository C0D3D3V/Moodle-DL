"""
The login on a web page with the real browser of Qt against the fake site. Each login runs in a process of its own, see
log_in_on_a_web_page.py.
"""

import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QUrl  # noqa: E402

# Not skipped: PySide6 always brings the browser, so its absence is a fault of the computer.
from moodle_dl.gui.web_login_view import WebLoginView  # noqa: E402
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN  # noqa: E402
from tests.fake_web_login import LAUNCH_PAGE, LOGIN_PAGE, make_answer  # noqa: E402

pytestmark = pytest.mark.gui

LIMIT_SECONDS = 180


def log_in(site, folder, *options: str, visits: tuple[str, ...] = ()) -> tuple[str, str]:
    "@return: How it ended, and everything that the program has written"
    program = [sys.executable, '-m', 'tests.gui.log_in_on_a_web_page', str(folder), site.web_login.wwwroot]
    output = folder.parent / 'output.txt'
    # Not a pipe: a process of the browser that still runs would keep it open.
    with output.open('w', encoding='utf-8') as output_file:
        subprocess.run(
            [*program, site.username, site.password, *options],
            stdout=output_file,
            stderr=subprocess.STDOUT,
            env=os.environ | {'VISITS': json.dumps(visits), 'PYTHONIOENCODING': 'utf-8'},
            timeout=LIMIT_SECONDS,
            check=False,
        )
    shown = output.read_text(encoding='utf-8', errors='replace')
    reports = [json.loads(line) for line in shown.splitlines() if line.startswith('{"saves_on_disk"')]
    assert reports, shown
    assert reports[-1]['saves_on_disk'] is False
    assert reports[-1]['unknown_schemes'] == 'DisallowUnknownUrlSchemes'
    return reports[-1]['result'], shown


def saved_tokens(folder) -> tuple[str, str] | None:
    path = folder / 'config.json'
    if not path.exists():
        return None
    config = json.loads(path.read_text(encoding='utf-8'))
    return config['token'], config['privatetoken']


@pytest.mark.parametrize(
    'settings',
    [
        {},
        {'type_of_login': 2, 'forced_scheme': 'uniapp', 'folder': '/moodle'},
        {'type_of_login': 3, 'forced_scheme': '', 'returns_to_the_launch': False},
    ],
    ids=['default settings', 'browser, app of a university, in a folder', 'the login forgets its target'],
)
def test_a_login_in_the_browser_is_saved(fake_moodle, workdir, settings):
    for name, value in settings.items():
        setattr(fake_moodle.web_login, name, value)

    said, shown = log_in(fake_moodle, workdir)

    assert said == 'logged in', shown
    assert saved_tokens(workdir) == (TOKEN, PRIVATE_TOKEN)
    assert [secret for secret in (TOKEN, PRIVATE_TOKEN, '://token=', fake_moodle.password) if secret in shown] == []


def test_a_moodle_that_never_comes_back_is_reported(fake_moodle, workdir):
    fake_moodle.web_login.returns_to_the_launch = False

    said, shown = log_in(fake_moodle, workdir)

    assert said == 'not offered', shown
    assert saved_tokens(workdir) is None


def test_the_link_of_another_page_is_no_answer(fake_moodle, workdir):
    "Also a page of the same Moodle, for example of a course, could show such a link."
    forged = make_answer(fake_moodle.web_login.wwwroot, 'guessed', 'f' * 32)
    fake_moodle.web_login.more_of_the_login_page = f'<a id="launchapp" href="{forged}">Click here</a>'

    said, shown = log_in(fake_moodle, workdir)

    assert said == 'logged in', shown
    assert saved_tokens(workdir) == (TOKEN, PRIVATE_TOKEN)
    assert any(request.startswith(f'POST {LOGIN_PAGE}') for request in fake_moodle.requests)


def test_the_home_page_is_no_dead_end(fake_moodle, workdir):
    "For example after Cancel on a page of the university"
    said, shown = log_in(fake_moodle, workdir, visits=('/', LOGIN_PAGE, '/', LOGIN_PAGE))

    assert said == 'logged in', shown


def test_a_moodle_whose_login_page_is_the_home_page_lets_the_user_log_in_there(fake_moodle, workdir):
    fake_moodle.web_login.redirects[LOGIN_PAGE] = '/'
    fake_moodle.web_login.has_login_on_the_home_page = True

    said, shown = log_in(fake_moodle, workdir)

    assert said == 'logged in', shown


def test_a_link_that_opens_no_page_is_no_failure(fake_moodle, workdir):
    said, shown = log_in(fake_moodle, workdir, visits=('mailto:help@moodle.invalid',))

    assert said == 'logged in', shown


@pytest.mark.parametrize('page', [LAUNCH_PAGE, LOGIN_PAGE])
def test_no_page_without_encryption_is_opened(https_moodle, fake_moodle, workdir, page):
    https_moodle.web_login.redirects[page] = fake_moodle.base_url + 'login/index.php'

    said, shown = log_in(https_moodle, workdir, '--skip-cert-verify')

    assert said == 'unencrypted', shown
    assert fake_moodle.requests == []


def test_a_login_over_https_with_a_certificate_that_the_user_accepts(https_moodle, workdir):
    said, shown = log_in(https_moodle, workdir, '--skip-cert-verify')

    assert said == 'logged in', shown


CERTIFICATES = {
    'of the moodle, accepted': (True, 'https://moodle.invalid/login', 'accepted'),
    'of the moodle, not accepted': (False, 'https://moodle.invalid/login', 'rejected'),
    'of another host': (True, 'https://login.uni.invalid/', 'rejected'),
    'of another port': (True, 'https://moodle.invalid:8443/', 'rejected'),
}


@pytest.mark.parametrize(('is_accepted', 'address', 'expected'), CERTIFICATES.values(), ids=CERTIFICATES)
def test_only_the_certificate_of_the_moodle_can_be_accepted(is_accepted, address, expected):
    answers = []
    error = SimpleNamespace(
        url=lambda: QUrl(address),
        acceptCertificate=lambda: answers.append('accepted'),
        rejectCertificate=lambda: answers.append('rejected'),
    )
    view = SimpleNamespace(_accept_any_certificate=is_accepted, _site=QUrl('https://moodle.invalid/'))

    WebLoginView._on_certificate_error(view, error)

    assert answers == [expected]


def test_a_page_that_can_not_be_reached_is_reported(fake_moodle, workdir):
    fake_moodle.web_login.redirects[LAUNCH_PAGE] = 'http://127.0.0.1:1/'

    said, shown = log_in(fake_moodle, workdir)

    assert said == 'not offered', shown
