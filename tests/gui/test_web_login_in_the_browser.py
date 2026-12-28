"""
The login on a web page with the real browser of Qt against the fake site. Each login runs in a process of its own, see
log_in_on_a_web_page.py.
"""

import json
import subprocess
import sys

import pytest

pytest.importorskip('PySide6.QtWebEngineWidgets')

from tests.fake_moodle import PRIVATE_TOKEN, TOKEN  # noqa: E402
from tests.fake_web_login import LOGIN_PAGE, make_answer  # noqa: E402

pytestmark = pytest.mark.gui

LIMIT_SECONDS = 180


def log_in(site, folder) -> tuple[str, subprocess.CompletedProcess]:
    program = [sys.executable, '-m', 'tests.gui.log_in_on_a_web_page', str(folder), site.web_login.wwwroot]
    result = subprocess.run(
        [*program, site.username, site.password], capture_output=True, text=True, timeout=LIMIT_SECONDS, check=False
    )
    assert result.stdout, result.stderr
    said = json.loads(result.stdout.splitlines()[-1])
    assert said['saves_on_disk'] == [False]
    return said['result'], result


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

    said, result = log_in(fake_moodle, workdir)

    assert said == 'logged in', result.stderr
    assert saved_tokens(workdir) == (TOKEN, PRIVATE_TOKEN)
    shown = result.stdout + result.stderr
    assert [secret for secret in (TOKEN, PRIVATE_TOKEN, '://token=', fake_moodle.password) if secret in shown] == []


def test_a_moodle_that_never_comes_back_is_reported(fake_moodle, workdir):
    fake_moodle.web_login.returns_to_the_launch = False

    said, result = log_in(fake_moodle, workdir)

    assert said == 'not offered', result.stderr
    assert saved_tokens(workdir) is None


def test_the_link_of_another_page_is_no_answer(fake_moodle, workdir):
    "Also a page of the same Moodle, for example of a course, could show such a link."
    forged = make_answer(fake_moodle.web_login.wwwroot, 'guessed', 'f' * 32)
    fake_moodle.web_login.more_of_the_login_page = f'<a id="launchapp" href="{forged}">Click here</a>'

    said, result = log_in(fake_moodle, workdir)

    assert said == 'logged in', result.stderr
    assert saved_tokens(workdir) == (TOKEN, PRIVATE_TOKEN)
    assert any(request.startswith(f'POST {LOGIN_PAGE}') for request in fake_moodle.requests)
