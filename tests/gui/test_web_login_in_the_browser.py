"""
The login on a web page with the real browser of Qt against the fake site. Each login runs in a process of its own, see
log_in_on_a_web_page.py.
"""

import json
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QUrl  # noqa: E402

# Not skipped: PySide6 always brings the browser, so its absence is a fault of the computer.
from moodle_dl.gui.web_login_view import WebLoginView  # noqa: E402
from moodle_dl.types import MoodleURL  # noqa: E402
from tests.fake_moodle import PRIVATE_TOKEN, TOKEN  # noqa: E402
from tests.fake_web_login import LAUNCH_PAGE, LOGIN_PAGE, make_answer  # noqa: E402
from tests.gui.helpers import run_program_with_browser  # noqa: E402

pytestmark = pytest.mark.gui

LIMIT_SECONDS = 180


def run_helper(site, folder, *options: str, visits: tuple[str, ...] = (), **environment: str) -> tuple[dict, str]:
    "@return: What the helper reports, and how it ended with everything that it has written"
    program = [sys.executable, '-m', 'tests.gui.log_in_on_a_web_page', str(folder), site.web_login.wwwroot]
    status, output = run_program_with_browser(
        [*program, site.username, site.password, *options],
        folder.parent / 'output.txt',
        LIMIT_SECONDS,
        **environment,
        VISITS=json.dumps(visits),
        PYTHONIOENCODING='utf-8',
    )
    shown = f'The program ended with status {status} and wrote:\n{output}'
    reports = [json.loads(line) for line in output.splitlines() if line.startswith('{"events"')]
    assert reports, shown
    return reports[-1], shown


def run_login(*args, **kwargs) -> tuple[dict, str]:
    report, shown = run_helper(*args, **kwargs)
    assert 'saves_on_disk' in report, f'The built-in browser was not opened. {shown}'
    assert report['saves_on_disk'] is False
    assert report['unknown_schemes'] == 'DisallowUnknownUrlSchemes'
    return report, shown


def log_in(*args, **kwargs) -> tuple[str, str]:
    report, shown = run_login(*args, **kwargs)
    return report['result'], shown


def saved_tokens(folder) -> tuple[str, str] | None:
    path = folder / 'config.json'
    if not path.exists():
        return None
    config = json.loads(path.read_text(encoding='utf-8'))
    return config['token'], config['privatetoken']


@pytest.mark.parametrize('user_info', ['', 'user:geheim@'])
def test_the_built_in_browser_gets_the_password_of_the_web_server(user_info):
    opened = []
    login = SimpleNamespace(
        site=MoodleURL(False, f'{user_info}moodle.invalid', '/'), start_address='https://moodle.invalid/launch?a=1'
    )

    WebLoginView.open(SimpleNamespace(web_login=login, _page=SimpleNamespace(setUrl=opened.append)))

    assert [address.toString() for address in opened] == [f'https://{user_info}moodle.invalid/launch?a=1']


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

    assert said == 'only password', shown
    assert saved_tokens(workdir) is None


def test_with_another_type_of_login_the_normal_browser_is_left(fake_moodle, workdir):
    "Here the Moodle leads to the home page also after the second try."
    fake_moodle.web_login.type_of_login = 2
    fake_moodle.web_login.redirects[LAUNCH_PAGE] = '/my/'

    said, shown = log_in(fake_moodle, workdir)

    assert said == 'not offered', shown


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


ONLY_PASSWORD = 'This Moodle does not let Moodle-DL in after this login,'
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


def test_the_user_can_go_on_without_encryption(https_moodle, fake_moodle, workdir):
    https_moodle.web_login.type_of_login = 2
    https_moodle.web_login.redirects[LOGIN_PAGE] = fake_moodle.base_url + 'login/index.php'

    report, shown = run_login(https_moodle, workdir, '--skip-cert-verify', ACCEPT_HTTP='1')

    assert report['result'] == 'opened without encryption', shown
    assert fake_moodle.requests[0] == 'GET /login/index.php'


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
    "User name and password work there. The normal browser would fail too."
    fake_moodle.web_login.knows_that_somebody_just_logged_in = False

    report, shown = run_login(fake_moodle, workdir)

    assert report['result'] == 'only password', shown
    assert report['message'].startswith(ONLY_PASSWORD)
    # The user may go on, but it will not work, so the warning stays.
    assert report['message_at_the_end'] == report['message']


def test_the_warning_comes_back_after_a_page_without_encryption_was_refused(https_moodle, fake_moodle, workdir):
    https_moodle.web_login.knows_that_somebody_just_logged_in = False
    https_moodle.web_login.more_of_the_login_page = f'<a id="university" href="{fake_moodle.base_url}">Login</a>'

    report, shown = run_login(https_moodle, workdir, '--skip-cert-verify', AFTER_THE_WARNING='#university')

    assert report['events'][-3:] == ['only password', 'unencrypted', 'only password'], shown
    assert report['message_at_the_end'].startswith(ONLY_PASSWORD)


def test_a_browser_that_stops_leads_to_the_normal_one(fake_moodle, workdir):
    report, shown = run_login(fake_moodle, workdir, END_THE_BROWSER='1')

    assert report['result'] == 'stopped', shown
    assert report['message'] == 'The built-in browser has stopped. Your normal browser works too.'


def test_a_browser_that_does_not_start_leads_to_the_normal_one(fake_moodle, workdir):
    report, shown = run_helper(fake_moodle, workdir, CHECK_OF_THE_BROWSER='raise SystemExit("no usable sandbox")')

    assert report['result'] == 'not opened: DOES_NOT_START', shown
    assert report['message'].startswith('The login page can not open in this window')
    assert 'its check ended with status 1: no usable sandbox' in shown


def test_the_login_page_of_google_gets_an_advice_as_long_as_it_is_there(fake_moodle, workdir):
    page_of_google = fake_moodle.base_url.replace('127.0.0.1', 'localhost') + 'login/index.php'

    report, shown = run_login(fake_moodle, workdir, visits=(page_of_google,), HOST_OF_GOOGLE='localhost')

    assert report['events'][:2] == ['shown', 'google'], shown
    assert report['message'].startswith('Google often refuses the login in this window.')
    assert report['message_at_the_end'].startswith(GO_ON)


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
