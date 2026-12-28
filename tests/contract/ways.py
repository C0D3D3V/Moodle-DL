"""The three ways to the core. Each does the same work, and a check compares what the user gets."""

import asyncio
import base64
import json
import logging
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from moodle_dl import config
from moodle_dl.config import ConfigHelper
from moodle_dl.core.courses import fetch_courses, fetch_sections
from moodle_dl.core.login import log_in_with_password, log_in_with_sso_answer, save_login
from moodle_dl.core.session import Session
from moodle_dl.database import StateRecorder
from moodle_dl.downloader.fake_download_service import FakeDownloadService
from moodle_dl.error_text import describe_error_with_type
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.notifications import get_all_notify_services
from moodle_dl.notifications.notifier import notify_about_failed_downloads, notify_about_pending_changes
from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter
from tests.conftest import make_opts, run_cli, sync
from tests.gui.helpers import WAIT_MS

WRITES_THE_CONFIG = 'config.json is written'


def sso_answer(*tokens: str) -> str:
    "To which address Moodle leads the browser after the login"
    return 'moodledl://token=' + base64.b64encode(':::'.join(('signature', *tokens)).encode()).decode()


@dataclass
class Login:
    is_successful: bool
    # Everything that the user, the console and the log showed
    shown: str


class Way:
    name: str
    # The command line gets a new token only for the address in the config.
    asks_for_the_address = True

    def __init__(self, folder: Path):
        self.folder = folder


class InThisProcess(Way):
    def __init__(self, folder: Path, caplog, capsys, monkeypatch):
        super().__init__(folder)
        self.caplog = caplog
        self.capsys = capsys
        # caplog shows the lines before the registered secrets are replaced.
        caplog.set_level(logging.DEBUG)

        write = config.replace_private_file

        def report_and_write(path, content):
            logging.debug(WRITES_THE_CONFIG)
            write(path, content)

        monkeypatch.setattr(config, 'replace_private_file', report_and_write)
        self.monkeypatch = monkeypatch

    def send_telegram_to(self, address: str) -> None:
        self.monkeypatch.setattr(TelegramShooter, 'API_URL', address)

    def _opts_and_config(self, *flags: str):
        opts = make_opts(self.folder, *flags)
        loaded_config = ConfigHelper(opts)
        loaded_config.load()
        return opts, loaded_config

    def _output(self) -> str:
        return self.caplog.text + ''.join(self.capsys.readouterr())


class Core(InThisProcess):
    name = 'core'

    def _log_in(self, function: Callable, address: str, *args) -> Login:
        try:
            function(Session(*self._opts_and_config()), MoodleService.parse_moodle_url(address), *args)
        except Exception as error:
            return Login(False, describe_error_with_type(error) + self._output())
        return Login(True, self._output())

    def log_in_with_password(self, address: str, username: str, password: str) -> Login:
        return self._log_in(log_in_with_password, address, username, password)

    def log_in_with_sso_answer(self, address: str, answer: str) -> Login:
        return self._log_in(log_in_with_sso_answer, address, answer)

    def log_in_with_token(self, address: str, token: str) -> Login:
        return self._log_in(save_login, address, token)

    def names_of_courses(self) -> list[str]:
        return [course.fullname for course in fetch_courses(Session(*self._opts_and_config()))]

    def names_of_sections(self, course_id: int, _number_in_the_list: int) -> list[str]:
        return [section['name'] for section in fetch_sections(Session(*self._opts_and_config()), course_id)]

    def sync(self, *flags: str) -> None:
        opts, loaded_config = self._opts_and_config(*flags)
        failed = []
        if opts.without_downloading_files:
            database = StateRecorder(loaded_config, opts)
            changes = asyncio.run(MoodleService(loaded_config, opts).fetch_state(database))
            FakeDownloadService(changes, loaded_config, opts, database).run()
        else:
            _, failed = sync(loaded_config, opts)
        services = get_all_notify_services(loaded_config)
        notify_about_pending_changes(services, StateRecorder(loaded_config, opts))
        notify_about_failed_downloads(services, failed)


class CommandLine(Way):
    name = 'command line'
    asks_for_the_address = False
    REPORT_WRITES = (
        'import moodle_dl.config as config\n'
        'write = config.replace_private_file\n'
        f'config.replace_private_file = lambda *args: (print({WRITES_THE_CONFIG!r}), write(*args))\n'
    )

    def __init__(self, folder: Path):
        super().__init__(folder)
        self._redirect_telegram = ''

    def _run(self, *args: str, prepare: str = '') -> subprocess.CompletedProcess:
        return run_cli('--path', str(self.folder), '--verbose', *args, prepare=self.REPORT_WRITES + prepare)

    def send_telegram_to(self, address: str) -> None:
        self._redirect_telegram = (
            'from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter\n'
            f'TelegramShooter.API_URL = {address!r}\n'
        )

    def sync(self, *flags: str) -> None:
        result = self._run(*flags, prepare=self._redirect_telegram)
        assert result.returncode == 0, result.stdout + result.stderr

    def _log_in(self, *args: str, prepare: str = '') -> Login:
        result = self._run('--new-token', *args, prepare=prepare)
        shown = result.stdout + result.stderr
        says_so = 'Token successfully saved!' in shown
        assert says_so == (result.returncode == 0), shown
        return Login(says_so, shown)

    def log_in_with_password(self, _address: str, username: str, password: str) -> Login:
        return self._log_in('--username', username, '--password', password)

    def log_in_with_sso_answer(self, _address: str, answer: str) -> Login:
        return self._log_in('--sso', prepare=f'import builtins\nbuiltins.input = lambda *_: {answer!r}\n')

    def log_in_with_token(self, _address: str, token: str) -> Login:
        return self._log_in('--token', token)

    def _lists_offered_by_the_wizard(self, number_of_the_course: int = 0) -> list[list[str]]:
        "In their order: the courses, and the sections of the course with this number, counted from 1."
        shown_by = (
            'import builtins, json\n'
            'from moodle_dl.cli.prompts import Cutie\n'
            f'chosen = iter([{number_of_the_course}, 0])\n'
            'def select_multiple(options, ticked_indices):\n'
            '    print("OFFERED", json.dumps(options))\n'
            '    return ticked_indices\n'
            'Cutie.select_multiple = select_multiple\n'
            'Cutie.select = lambda **_: next(chosen)\n'
            'Cutie.prompt_yes_or_no = lambda question, **_: "individual sections" in question\n'
            'builtins.input = lambda *_: ""\n'
        )
        output = self._run('--config', prepare=shown_by).stdout
        return [json.loads(line.removeprefix('OFFERED ')) for line in output.splitlines() if 'OFFERED ' in line]

    def names_of_courses(self) -> list[str]:
        return [_without_id(option) for option in self._lists_offered_by_the_wizard()[0]]

    def names_of_sections(self, _course_id: int, number_in_the_list: int) -> list[str]:
        return [_without_id(option) for option in self._lists_offered_by_the_wizard(number_in_the_list)[1]]


def _without_id(option: str) -> str:
    return option.split(maxsplit=1)[1]


class Gui(InThisProcess):
    name = 'gui'

    def __init__(self, folder: Path, caplog, capsys, monkeypatch, qtbot):
        super().__init__(folder, caplog, capsys, monkeypatch)
        self.qtbot = qtbot

    def _show(self, widget_class, *args, flags: tuple[str, ...] = ()):
        opts, loaded_config = self._opts_and_config(*flags)
        widget = widget_class(loaded_config, opts, *args)
        self.qtbot.addWidget(widget)
        return widget

    def _log_in(self, address: str, fill_in_and_start: Callable) -> Login:
        from moodle_dl.gui.pages.login_page import LoginPage

        page = self._show(LoginPage)
        page.url_input.setText(address)
        successes = []
        page.login_successful.connect(lambda: successes.append(True))
        fill_in_and_start(page)
        self.qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
        messages = (page.address_status, page.normal_status, page.sso_status, page.token_status)
        return Login(bool(successes), self._output() + '\n'.join(message.text() for message in messages))

    def log_in_with_password(self, address: str, username: str, password: str) -> Login:
        def fill_in_and_start(page):
            page.username_input.setText(username)
            page.password_input.setText(password)
            page.login_btn.click()

        return self._log_in(address, fill_in_and_start)

    def log_in_with_sso_answer(self, address: str, answer: str) -> Login:
        def answer_like_the_browser(page):
            page._sso_moodle_url = page._read_address()
            page._on_sso_token_received(answer)

        return self._log_in(address, answer_like_the_browser)

    def log_in_with_token(self, address: str, token: str) -> Login:
        def fill_in_and_start(page):
            page.login_methods['token'].radio.click()
            page.token_input.setText(token)
            page.token_login_btn.click()

        return self._log_in(address, fill_in_and_start)

    def names_of_courses(self) -> list[str]:
        from moodle_dl.gui.pages.config_page import ConfigPage

        page = self._show(ConfigPage)
        page.fetch_btn.click()
        self.qtbot.waitUntil(lambda: bool(page._course_checkboxes), timeout=WAIT_MS)
        return [checkbox.text() for checkbox in page._course_checkboxes.values()]

    def names_of_sections(self, course_id: int, _number_in_the_list: int) -> list[str]:
        from moodle_dl.gui.dialogs.course_options_dialog import CourseOptionsDialog

        dialog = self._show(CourseOptionsDialog, course_id, 'Any course')
        dialog.load_sections_btn.click()
        self.qtbot.waitUntil(lambda: bool(dialog._section_checkboxes), timeout=WAIT_MS)
        return [checkbox.text() for checkbox in dialog._section_checkboxes.values()]

    def sync(self, *flags: str) -> None:
        from moodle_dl.gui.pages.download_page import DownloadPage

        self.monkeypatch.setattr('moodle_dl.gui.pages.download_page.tell', lambda *_args, **_details: None)
        page = self._show(DownloadPage, flags=flags)

        def wait_for_the_end():
            # The button is shown after the scan, and again after the notifications.
            self.qtbot.waitUntil(lambda: not page.scan_btn.isHidden() and not page._workers.is_running, timeout=WAIT_MS)

        page.on_show()
        wait_for_the_end()
        if not page.start_btn.isHidden():
            page.start_btn.click()
            wait_for_the_end()
