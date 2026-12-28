"""The second process that finds out whether the built-in browser starts."""

import asyncio
import logging
import sys

import pytest

pytest.importorskip('PySide6')

from moodle_dl.gui import browser_check  # noqa: E402
from moodle_dl.gui.browser_check import does_browser_start  # noqa: E402
from tests.gui.helpers import ENVIRONMENT_OF_THE_BROWSER, WAIT_MS  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture(autouse=True)
def no_answer_yet(monkeypatch):
    monkeypatch.setattr(browser_check, '_does_start', None)


@pytest.fixture
def use_program(monkeypatch):
    "A program in place of Moodle-DL. @return: The processes that were started"
    processes = []

    class Process(browser_check.subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            processes.append(self)

    monkeypatch.setattr(browser_check.subprocess, 'Popen', Process)

    def use(code: str):
        monkeypatch.setattr(browser_check, '_check_command', lambda: [sys.executable, '-c', code])
        return processes

    return use


def test_the_real_browser_starts_through_moodle_dl_itself(monkeypatch, tmp_path):
    for name, value in ENVIRONMENT_OF_THE_BROWSER.items():
        monkeypatch.setenv(name, value)
    # A slow computer is no failure here.
    monkeypatch.setattr(browser_check, 'LIMIT_SECONDS', 2 * WAIT_MS / 1000)
    # A file of a course must not be taken for a module of Python.
    (tmp_path / 'json.py').write_text('raise SystemExit(7)')
    monkeypatch.chdir(tmp_path)

    assert asyncio.run(does_browser_start())


def test_the_answer_is_remembered(use_program):
    processes = use_program('')

    assert [asyncio.run(does_browser_start()) for _ in range(2)] == [True, True]
    assert len(processes) == 1


@pytest.mark.parametrize('status', [1, 133])
def test_the_reason_of_a_failure_stands_in_the_log(use_program, caplog, status):
    use_program(f'import os; os.write(2, b"no usable sandbox"); os._exit({status})')

    assert not asyncio.run(does_browser_start())

    (record,) = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert f'ended with status {status}: no usable sandbox' in record.getMessage()


def test_a_check_that_hangs_is_ended(use_program, monkeypatch):
    monkeypatch.setattr(browser_check, 'LIMIT_SECONDS', 0)
    processes = use_program('import time; time.sleep(600)')

    assert not asyncio.run(does_browser_start())
    assert processes[0].returncode is not None


def test_a_program_that_can_not_start_is_no_crash(monkeypatch, tmp_path):
    monkeypatch.setattr(browser_check, '_check_command', lambda: [str(tmp_path / 'gone')])

    assert not asyncio.run(does_browser_start())


def test_a_check_that_was_stopped_says_nothing_about_the_browser(use_program):
    processes = use_program('import time; time.sleep(600)')

    async def stop_the_check():
        check = asyncio.create_task(does_browser_start())
        while not processes:
            await asyncio.sleep(0)
        check.cancel()
        with pytest.raises(asyncio.CancelledError):
            await check

    asyncio.run(stop_the_check())

    assert processes[0].returncode is not None
    assert browser_check._does_start is None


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
