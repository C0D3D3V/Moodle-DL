"""The second process that finds out whether the built-in browser starts."""

import asyncio
import logging
import os
import subprocess
import sys

import pytest

pytest.importorskip('PySide6')

from moodle_dl.core.login_ways import LoginWay  # noqa: E402
from moodle_dl.gui import browser_check, login_workers  # noqa: E402
from moodle_dl.gui.browser_check import BrowserFault, find_browser_fault  # noqa: E402
from moodle_dl.gui.workers import AsyncWorker  # noqa: E402
from tests.gui.helpers import ENVIRONMENT_OF_THE_BROWSER, WAIT_MS, choose_way, open_ways  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture(autouse=True)
def no_answer_yet(monkeypatch):
    monkeypatch.setattr(browser_check, '_is_checked', False)
    monkeypatch.setattr(browser_check, '_fault_of_the_check', None)


@pytest.fixture
def use_program(monkeypatch):
    "A program in place of Moodle-DL. @return: The processes that were started"
    processes = []

    class Process(browser_check.subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            processes.append(self)

    monkeypatch.setattr(browser_check.subprocess, 'Popen', Process)
    # A slow computer is no failure here.
    monkeypatch.setattr(browser_check, 'LIMIT_SECONDS', WAIT_MS / 1000)

    def use(code: str):
        monkeypatch.setattr(browser_check, '_check_command', lambda: [sys.executable, '-c', code])
        return processes

    return use


def test_the_real_browser_starts_through_moodle_dl_itself(monkeypatch, tmp_path):
    for name, value in ENVIRONMENT_OF_THE_BROWSER.items():
        monkeypatch.setenv(name, value)
    # A slow computer is no failure here.
    monkeypatch.setattr(browser_check, 'LIMIT_SECONDS', browser_check.SECONDS_UNTIL_THE_CHECK_ENDS_ITSELF)
    # A file of a course must not be taken for a module of Python.
    (tmp_path / 'json.py').write_text('raise SystemExit(7)')
    monkeypatch.chdir(tmp_path)

    assert asyncio.run(find_browser_fault()) is None


def test_the_answer_is_remembered(use_program):
    processes = use_program('')

    assert [asyncio.run(find_browser_fault()) for _ in range(2)] == [None, None]
    assert len(processes) == 1


@pytest.mark.parametrize('status', [1, 133])
def test_the_reason_of_a_failure_stands_in_the_log(use_program, caplog, status):
    use_program(f'import os; os.write(2, b"no usable sandbox"); os._exit({status})')

    assert asyncio.run(find_browser_fault()) is BrowserFault.DOES_NOT_START

    (record,) = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert f'ended with status {status}: no usable sandbox' in record.getMessage()


def test_a_check_that_hangs_is_ended_and_the_next_one_can_succeed(use_program, monkeypatch):
    monkeypatch.setattr(browser_check, 'LIMIT_SECONDS', 0)
    processes = use_program('import time; time.sleep(600)')
    slow = asyncio.run(find_browser_fault())
    monkeypatch.setattr(browser_check, 'LIMIT_SECONDS', WAIT_MS / 1000)
    use_program('')

    assert slow is BrowserFault.TOO_SLOW
    assert processes[0].returncode is not None
    assert asyncio.run(find_browser_fault()) is None


def test_a_browser_that_failed_is_not_tried_again(use_program):
    processes = use_program('raise SystemExit(1)')

    assert [asyncio.run(find_browser_fault()) for _ in range(2)] == [BrowserFault.DOES_NOT_START] * 2
    assert len(processes) == 1


def test_a_program_that_can_not_start_is_no_crash(monkeypatch, tmp_path):
    monkeypatch.setattr(browser_check, '_check_command', lambda: [str(tmp_path / 'gone')])

    assert asyncio.run(find_browser_fault()) is BrowserFault.DOES_NOT_START


def test_a_check_that_was_stopped_says_nothing_about_the_browser(use_program):
    processes = use_program('import time; time.sleep(600)')

    async def stop_the_check():
        check = asyncio.create_task(find_browser_fault())
        while not processes:
            await asyncio.sleep(0)
        check.cancel()
        with pytest.raises(asyncio.CancelledError):
            await check

    asyncio.run(stop_the_check())

    assert processes[0].returncode is not None
    assert not browser_check._is_checked


@pytest.mark.parametrize(
    ('error', 'fault'),
    [
        (ModuleNotFoundError("No module named 'PySide6.QtWebEngineCore'"), BrowserFault.NOT_INSTALLED),
        (ImportError('libnss3.so: cannot open shared object file'), BrowserFault.DOES_NOT_START),
    ],
    ids=['not installed', 'library missing'],
)
def test_the_reason_why_the_browser_can_not_be_loaded_stands_in_the_log(monkeypatch, caplog, use_program, error, fault):
    monkeypatch.setattr(browser_check, '_import_error', error)
    processes = use_program('')

    assert asyncio.run(find_browser_fault()) is fault

    (record,) = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert str(error) in record.getMessage()
    assert processes == []


def test_closing_the_window_ends_a_check_that_hangs(window, qtbot, fake_moodle, monkeypatch, use_program):
    monkeypatch.setattr(login_workers, 'find_browser_fault', find_browser_fault)
    monkeypatch.setattr(browser_check, 'LIMIT_SECONDS', 600)
    processes = use_program('import time; time.sleep(600)')
    main_window = window()
    page = main_window.login_page
    open_ways(page, qtbot, fake_moodle.base_url)
    choose_way(page, LoginWay.LOGIN_PAGE)
    qtbot.waitUntil(lambda: bool(processes), timeout=WAIT_MS)

    main_window.close()

    assert AsyncWorker.wait_for_running(WAIT_MS / 1000)
    assert processes[0].returncode is not None


def test_a_check_whose_window_hangs_ends_without_moodle_dl():
    hangs = (
        'import time\n'
        'from moodle_dl.gui import browser_check\n'
        'from PySide6.QtWebEngineWidgets import QWebEngineView\n'
        'QWebEngineView.show = lambda _view: time.sleep(600)\n'
        'browser_check.SECONDS_UNTIL_THE_CHECK_ENDS_ITSELF = 1\n'
        'browser_check.run_browser_check()\n'
    )

    ended = subprocess.run(
        [sys.executable, '-c', hangs],
        env=os.environ | ENVIRONMENT_OF_THE_BROWSER,
        capture_output=True,
        timeout=2 * WAIT_MS / 1000,
        check=False,
    )

    assert ended.returncode == 1


def test_the_check_opens_the_login_page_of_a_moodle(https_moodle):
    https_moodle.web_login.type_of_login = 3

    ended = subprocess.run(
        [*browser_check._check_command(), https_moodle.base_url],
        env=os.environ | ENVIRONMENT_OF_THE_BROWSER,
        capture_output=True,
        timeout=browser_check.SECONDS_UNTIL_THE_CHECK_ENDS_ITSELF + WAIT_MS / 1000,
        check=False,
    )

    assert ended.returncode == 0, ended.stderr
    assert 'GET /login/index.php' in https_moodle.requests


def test_the_check_fails_if_no_moodle_answers():
    ended = subprocess.run(
        [*browser_check._check_command(), 'https://127.0.0.1:1/'],
        env=os.environ | ENVIRONMENT_OF_THE_BROWSER,
        capture_output=True,
        timeout=browser_check.SECONDS_UNTIL_THE_CHECK_ENDS_ITSELF + WAIT_MS / 1000,
        check=False,
    )

    assert ended.returncode == 1


def test_a_package_calls_its_own_program(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(tmp_path), raising=False)

    assert browser_check._check_command() == [sys.executable, '--check-built-in-browser']


@pytest.mark.parametrize('arguments', [['--check-built-in-browser'], ['--gui', '--check-built-in-browser']])
def test_both_programs_of_a_package_know_the_option(monkeypatch, arguments):
    from moodle_dl import main

    class Ended(Exception):
        pass

    def check():
        raise Ended

    monkeypatch.setattr(browser_check, 'run_browser_check', check)

    with pytest.raises(Ended):
        main.main(arguments)
