"""The three ways to the core. Each does the same work, and a check compares what the user gets."""

import asyncio
import json
import logging
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from moodle_dl import config_file
from moodle_dl.config import ConfigHelper
from moodle_dl.core.archive import delete_old_files, forget_files, load_missing_files, load_old_files
from moodle_dl.core.courses import fetch_courses, fetch_sections
from moodle_dl.core.login_ways import LoginWay
from moodle_dl.core.run_control import RunControl
from moodle_dl.core.session import Session
from moodle_dl.core.site_check import SiteCheck, check_site
from moodle_dl.core.skipping import always_skip, skip_this_time, stop_skipping
from moodle_dl.core.sync import SyncPlan, download, plan_sync, report_failed_run
from moodle_dl.core.sync import sync as run_sync
from moodle_dl.core.web_login import start_web_login
from moodle_dl.error_text import describe_error_with_type
from moodle_dl.failures import ExpiredLoginError
from moodle_dl.notifications import get_all_notify_services
from moodle_dl.notifications.telegram.telegram_shooter import TelegramShooter
from moodle_dl.types import Course, File
from tests.conftest import changed_files, make_opts, run_cli
from tests.gui.helpers import WAIT_MS, open_ways
from tests.logins import log_in_with_password, log_in_with_token, log_in_with_web_answer

WRITES_THE_CONFIG = 'config.json is written'


# In place of a random one, so that a test can make the answer before the login has started.
PASSPORT = 'f00dfeedc0ffee11decafbad99887766'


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

        write = config_file.replace_private_file

        def report_and_write(path, content):
            logging.debug(WRITES_THE_CONFIG)
            write(path, content)

        monkeypatch.setattr(config_file, 'replace_private_file', report_and_write)
        monkeypatch.setattr('moodle_dl.core.web_login.secrets.token_hex', lambda _length: PASSPORT)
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

    def _log_in(self, address: str, log_in: Callable[[Session, SiteCheck], None]) -> Login:
        session = Session(*self._opts_and_config())
        try:
            log_in(session, check_site(session, address, allow_http=True))
        except Exception as error:
            return Login(False, describe_error_with_type(error) + self._output())
        return Login(True, self._output())

    def log_in_with_password(self, address: str, username: str, password: str) -> Login:
        return self._log_in(
            address, lambda session, found: log_in_with_password(session, found.site, username, password)
        )

    def log_in_on_a_web_page(self, address: str, answer: str) -> Login:
        return self._log_in(
            address, lambda session, found: log_in_with_web_answer(session, start_web_login(found), answer)
        )

    def log_in_with_token(self, address: str, token: str) -> Login:
        return self._log_in(address, lambda session, found: log_in_with_token(session, found.site, token))

    def names_of_courses(self) -> list[str]:
        return [course.fullname for course in fetch_courses(Session(*self._opts_and_config()))]

    def names_of_sections(self, course_id: int, _number_in_the_list: int) -> list[str]:
        return [section['name'] for section in fetch_sections(Session(*self._opts_and_config()), course_id)]

    def sync(self, *flags: str) -> None:
        opts, loaded_config = self._opts_and_config(*flags)
        services = get_all_notify_services(loaded_config)
        try:
            run_sync(Session(opts, loaded_config), RunControl(), services)
        except ExpiredLoginError as error:
            report_failed_run(services, error)

    def _scan(self) -> tuple[Session, SyncPlan]:
        session = Session(*self._opts_and_config())
        return session, asyncio.run(plan_sync(session, RunControl(), keep_always_skipped=True))

    def sync_without(self, names: set[str], always: bool) -> None:
        session, plan = self._scan()
        files = _find(plan, names)
        if always:
            always_skip(session, plan, files)
        else:
            skip_this_time(plan, files)
        for course in plan.courses:
            course.files = [file for file in course.files if file.content_filename not in names]
        assert asyncio.run(download(session, plan, RunControl())) == []

    def stop_skipping(self, names: set[str]) -> None:
        session, plan = self._scan()
        stop_skipping(session, _find(plan, names))

    def missing_files(self) -> dict[str, list[str]]:
        courses = load_missing_files(Session(*self._opts_and_config()))
        return {course.fullname: sorted(file.content_filename for file in course.files) for course in courses}

    def download_again(self, name: str) -> None:
        session = Session(*self._opts_and_config())
        forget_files(
            session, [file for file in changed_files(load_missing_files(session)) if name in file.content_filename]
        )

    def delete_all_old_files(self) -> None:
        session = Session(*self._opts_and_config())
        delete_old_files(session, changed_files(load_old_files(session)))


def _find(plan: SyncPlan, names: set[str]) -> list[tuple[Course, File]]:
    return [(course, file) for course in plan.courses for file in course.files if file.content_filename in names]


class CommandLine(Way):
    name = 'command line'
    asks_for_the_address = False
    REPORT_WRITES = (
        'from moodle_dl import config_file\n'
        'write = config_file.replace_private_file\n'
        f'config_file.replace_private_file = lambda *args: (print({WRITES_THE_CONFIG!r}), write(*args))\n'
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
        output = result.stdout + result.stderr
        assert result.returncode == int('Your login has expired.' in output), output

    def _log_in(self, *args: str, prepare: str = '') -> Login:
        result = self._run('--new-token', *args, prepare=prepare)
        shown = result.stdout + result.stderr
        says_so = 'Token successfully saved!' in shown
        assert says_so == (result.returncode == 0), shown
        return Login(says_so, shown)

    def log_in_with_password(self, _address: str, username: str, password: str) -> Login:
        return self._log_in('--username', username, '--password', password)

    def log_in_on_a_web_page(self, _address: str, answer: str) -> Login:
        paste = (
            'import secrets\n'
            'from moodle_dl.cli import moodle_wizard\n'
            f'secrets.token_hex = lambda _length: {PASSPORT!r}\n'
            f'moodle_wizard.getpass = lambda _prompt: {answer!r}\n'
        )
        return self._log_in('--sso', prepare=paste)

    def log_in_with_token(self, _address: str, token: str) -> Login:
        return self._log_in('--token', token)

    def _lists_offered_by_the_wizard(self, number_of_the_course: int = 0) -> list[list[str]]:
        "In their order: the courses, and the sections of the course with this number, counted from 1."
        shown_by = (
            'import builtins, json\n'
            'from moodle_dl.cli.prompts import Cutie\n'
            # The course, its open quiz attempts, and no further course
            f'chosen = iter([{number_of_the_course}, 0, 0])\n'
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

    def _choose_stored_files(self, flag: str, course: int, names: set[str] | None) -> tuple[list[str], list[str]]:
        """
        @param course: Its number in the list of courses
        @param names: None chooses all files
        @return: The offered courses and files
        """
        choose = (
            'import json\n'
            'from moodle_dl.cli.prompts import Cutie\n'
            f'names = {names!r}\n'
            'def select(options):\n'
            '    print("OFFERED", json.dumps(options))\n'
            f'    return {course}\n'
            'def select_multiple(options, minimal_count=0):\n'
            '    if minimal_count == 1 or names is None:\n'
            '        return [0]\n'
            '    print("OFFERED", json.dumps(options[1:]))\n'
            '    return [n for n, option in enumerate(options) if any(name in option for name in names)]\n'
            'Cutie.select = select\n'
            'Cutie.select_multiple = select_multiple\n'
        )
        result = self._run(flag, prepare=choose)
        assert result.returncode == 0, result.stdout + result.stderr
        offered = [
            [_without_color(option) for option in json.loads(line.removeprefix('OFFERED '))]
            for line in result.stdout.splitlines()
            if line.startswith('OFFERED ')
        ]
        courses, files = [*offered, [], []][:2]
        return courses, files

    def missing_files(self) -> dict[str, list[str]]:
        courses, files = self._choose_stored_files('--manage-database', 0, set())
        found = dict.fromkeys(courses, files)
        for number, course in enumerate(courses[1:], start=1):
            found[course] = self._choose_stored_files('--manage-database', number, set())[1]
        return {course: sorted(files) for course, files in found.items()}

    def download_again(self, name: str) -> None:
        self._choose_stored_files('--manage-database', 0, {name})

    def delete_all_old_files(self) -> None:
        self._choose_stored_files('--delete-old-files', 0, None)

    def names_of_courses(self) -> list[str]:
        return [_without_id(option) for option in self._lists_offered_by_the_wizard()[0]]

    def names_of_sections(self, _course_id: int, number_in_the_list: int) -> list[str]:
        return [_without_id(option) for option in self._lists_offered_by_the_wizard(number_in_the_list)[1]]


def _without_id(option: str) -> str:
    return option.split(maxsplit=1)[1]


def _without_color(option: str) -> str:
    return re.sub(r'\x1b\[[0-9;]*m', '', option)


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
        from moodle_dl.gui.widgets.message import Message

        page = self._show(LoginPage)
        open_ways(page, self.qtbot, address)
        successes = []
        page.login_successful.connect(lambda: successes.append(True))
        fill_in_and_start(page)
        self.qtbot.waitUntil(lambda: not page._workers.is_running, timeout=WAIT_MS)
        messages = '\n'.join(message.text() for message in page.findChildren(Message))
        return Login(bool(successes), self._output() + messages)

    def log_in_with_password(self, address: str, username: str, password: str) -> Login:
        def fill_in_and_start(page):
            page.ways_step.username_input.setText(username)
            page.ways_step.password_input.setText(password)
            page.ways_step.login_btn.click()

        return self._log_in(address, fill_in_and_start)

    def log_in_on_a_web_page(self, address: str, answer: str) -> Login:
        from tests.gui.fake_browser import FakeWebLoginView

        self.monkeypatch.setattr('moodle_dl.gui.pages.login_in_built_in_browser.WebLoginView', FakeWebLoginView)

        def log_in_in_the_browser(page):
            page.ways_step.button_of(LoginWay.LOGIN_PAGE).click()
            self.qtbot.waitUntil(lambda: page.built_in_browser.web_view is not None, timeout=WAIT_MS)
            page.built_in_browser.web_view.answer_received.emit(answer)

        return self._log_in(address, log_in_in_the_browser)

    def log_in_with_token(self, address: str, token: str) -> Login:
        def fill_in_and_start(page):
            page.ways_step.button_of(LoginWay.TOKEN).click()
            page.token_login.token_input.setText(token)
            page.token_login.login_btn.click()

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

    def _wait_for_the_end(self, page) -> None:
        # The button is shown after the scan, and again after the notifications.
        self.qtbot.waitUntil(lambda: not page.scan_btn.isHidden() and not page._workers.is_running, timeout=WAIT_MS)

    def _scan(self, *flags: str):
        from moodle_dl.gui.pages.download_page import DownloadPage
        from moodle_dl.gui.updates import Updates

        self.monkeypatch.setattr('moodle_dl.gui.pages.download_page.tell', lambda *_args, **_details: None)
        page = self._show(DownloadPage, Updates(None), flags=flags)
        page.on_show()
        self._wait_for_the_end(page)
        return page

    def _download(self, page) -> None:
        if not page.start_btn.isHidden():
            page.start_btn.click()
            self._wait_for_the_end(page)

    def sync(self, *flags: str) -> None:
        self._download(self._scan(*flags))

    @staticmethod
    def _rows(page, names: set[str]) -> set[int]:
        return {row for row, (_, file) in enumerate(page._preview_model.entries()) if file.content_filename in names}

    def sync_without(self, names: set[str], always: bool) -> None:
        from PySide6.QtCore import Qt

        page = self._scan()
        model = page._preview_model
        for row in self._rows(page, names):
            model.setData(model.index(row, model.COL_SELECT), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
        (page.skip_bar.always_skip_btn if always else page.skip_bar.skip_btn).click()
        self._download(page)

    def stop_skipping(self, names: set[str]) -> None:
        page = self._scan()
        for row in sorted(self._rows(page, names)):
            page.table_view.row_action_requested.emit(row)

    def _open_dialog(self, dialog_class):
        self.monkeypatch.setattr(f'{dialog_class.__module__}.confirm', lambda *_, **__: True)
        dialog = self._show(dialog_class)
        self._wait_for_the_list(dialog)
        return dialog

    def _wait_for_the_list(self, dialog) -> None:
        self.qtbot.waitUntil(lambda: dialog.refresh_btn.isEnabled() and not dialog._workers.is_running, timeout=WAIT_MS)

    def _act(self, dialog) -> None:
        self.qtbot.waitUntil(dialog.action_btn.isEnabled, timeout=WAIT_MS)
        dialog.action_btn.click()
        self._wait_for_the_list(dialog)

    def _open_missing_files(self):
        from moodle_dl.gui.dialogs.missing_files_dialog import MissingFilesDialog

        return self._open_dialog(MissingFilesDialog)

    def missing_files(self) -> dict[str, list[str]]:
        return {
            course.text(0): sorted(course.child(number).text(0) for number in range(course.childCount()))
            for course in self._open_missing_files()._course_items()
        }

    def download_again(self, name: str) -> None:
        from PySide6.QtCore import Qt

        dialog = self._open_missing_files()
        course = dialog.tree.topLevelItem(0)
        for item in (course.child(number) for number in range(course.childCount())):
            if item.text(0) == name:
                item.setCheckState(0, Qt.CheckState.Checked)
        self._act(dialog)

    def delete_all_old_files(self) -> None:
        from moodle_dl.gui.dialogs.old_files_dialog import OldFilesDialog

        dialog = self._open_dialog(OldFilesDialog)
        dialog.tick_all_btn.click()
        self._act(dialog)
