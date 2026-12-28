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


def run_login(site, folder, *options: str, visits: tuple[str, ...] = ()) -> tuple[dict, str]:
    "@return: What the helper reports, and everything that the program has written"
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
    reports = [json.loads(line) for line in shown.splitlines() if line.startswith('{"events"')]
    assert reports, shown
    assert reports[-1]['saves_on_disk'] is False
    assert reports[-1]['unknown_schemes'] == 'DisallowUnknownUrlSchemes'
    return reports[-1], shown


def log_in(*args, **kwargs) -> tuple[str, str]:
    report, shown = run_login(*args, **kwargs)
    return report['result'], shown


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


NOT_OFFERED = 'The page did not load, or this Moodle does not offer this way.'
UNENCRYPTED = 'Moodle-DL stopped this login, because it would go on without encryption.'
GO_ON = 'Log in on the page of your university.'


@pytest.mark.parametrize('type_of_login', [1, 2])
@pytest.mark.parametrize('page', [LAUNCH_PAGE, LOGIN_PAGE])
def test_no_page_without_encryption_is_opened(https_moodle, fake_moodle, workdir, page, type_of_login):
    https_moodle.web_login.type_of_login = type_of_login
    https_moodle.web_login.redirects[page] = fake_moodle.base_url + 'login/index.php'

    report, shown = run_login(https_moodle, workdir, '--skip-cert-verify')

    assert report['result'] == 'unencrypted', shown
    assert report['events'].count('unencrypted') == 1
    assert 'not offered' not in report['events']
    assert report['message'].startswith(UNENCRYPTED)
    assert fake_moodle.requests == []
    # The next page is a good one, so the warning goes.
    assert report['message_at_the_end'].startswith(GO_ON)


@pytest.mark.parametrize(
    'way_out',
    ['<a id="university" href="{}">University login</a>', '<form action="{}"><button id="university"></button></form>'],
    ids=['link', 'form'],
)
def test_a_click_that_leads_to_a_page_without_encryption_is_explained(https_moodle, fake_moodle, workdir, way_out):
    "The login page stays, so only the message tells why the click does nothing."
    https_moodle.web_login.more_of_the_login_page = way_out.format(fake_moodle.base_url)

    report, shown = run_login(https_moodle, workdir, '--skip-cert-verify', visits=('#university',))

    # The second page is the next good one.
    assert report['events'] == ['shown', 'unencrypted', 'shown'], shown
    assert report['message'].startswith(UNENCRYPTED)
    assert report['message_at_the_end'].startswith(GO_ON)
    assert fake_moodle.requests == []


def test_a_second_factor_that_this_type_of_login_can_not_pass_is_reported(fake_moodle, workdir):
    "The message names user name and password, which work there."
    fake_moodle.web_login.knows_that_somebody_just_logged_in = False

    report, shown = run_login(fake_moodle, workdir)

    assert report['result'] == 'not offered', shown
    assert report['message'].startswith(NOT_OFFERED)
    assert 'user name and password' in report['message']
    # The user may go on, but it will not work, so the warning stays.
    assert report['message_at_the_end'] == report['message']


def test_a_login_that_ends_on_the_home_page_goes_on(fake_moodle, workdir):
    "Only the link to log out tells that somebody is logged in there."
    fake_moodle.web_login.type_of_login = 2
    fake_moodle.web_login.returns_to_the_launch = False
    fake_moodle.web_login.page_after_login = '/'

    said, shown = log_in(fake_moodle, workdir)

    assert said == 'logged in', shown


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
