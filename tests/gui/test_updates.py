"""Hints about updates, the section in the settings, the offer after a failed video, and the restart."""

import json
import os
import signal
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import QLocale, Qt  # noqa: E402

import moodle_dl  # noqa: E402
from moodle_dl.core.updates import NewProgram, UpdateError, UpdateProblem  # noqa: E402
from moodle_dl.gui import main_window as main_window_module  # noqa: E402
from moodle_dl.gui import restart, updates  # noqa: E402
from moodle_dl.gui.dialogs.moved_folder import MoveAnswer  # noqa: E402
from moodle_dl.gui.folder_memory import FolderMemory  # noqa: E402
from moodle_dl.gui.gui_settings import open_gui_settings  # noqa: E402
from moodle_dl.gui.i18n import install_translators  # noqa: E402
from moodle_dl.gui.pages import download_page  # noqa: E402
from moodle_dl.gui.updates import Step  # noqa: E402
from moodle_dl.gui.widgets import updates_section  # noqa: E402
from moodle_dl.part_for_videos import folder_of_updates  # noqa: E402
from tests.conftest import write_config  # noqa: E402
from tests.core.test_updates import index, install, server  # noqa: E402, F401
from tests.gui.helpers import WAIT_MS, add_course, let_qt_finish, shot  # noqa: E402
from tests.gui.isolation import with_an_own_profile  # noqa: E402
from tests.gui.layout_checks import cut_off_texts, is_in_sight, pages_that_scroll_sideways  # noqa: E402
from tests.gui.test_accessibility import problems_of  # noqa: E402
from tests.waiting import LIMIT_SECONDS, wait_until  # noqa: E402

pytestmark = pytest.mark.gui

INCLUDED, NEW, NEWER = '2026.11.14', '2026.12.12', '2026.12.24'
PROGRAM = NewProgram('99.5.0', 'Moodle-DL-Windows-Setup.exe')


class Websites:
    "What GitHub and PyPI know, and what the installation does"

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 22, 9)
        self.program: NewProgram | None = None
        self.videos: str | None = None
        self.is_reachable = True
        self.asked: list[str] = []
        self.installed = INCLUDED
        self.error: UpdateError | None = None
        self.may_install = threading.Event()
        self.may_install.set()
        self.installations = 0

    def _answer(self, name: str, answer):
        self.asked.append(name)
        if not self.is_reachable:
            raise UpdateError(UpdateProblem.NOT_REACHED, 'no network')
        return answer

    async def fetch_program(self):
        return self._answer('github', self.program)

    async def fetch_videos(self):
        return self._answer('pypi', self.videos)

    async def install(self):
        self.installations += 1
        assert self.may_install.wait(WAIT_MS / 1000)
        if self.error is not None:
            raise self.error
        if self.videos is not None:
            self.installed = self.videos
        return self.videos


@pytest.fixture
def websites(monkeypatch):
    websites = Websites()
    monkeypatch.setattr(updates, '_now', lambda: websites.now)
    monkeypatch.setattr(updates, 'fetch_new_program', websites.fetch_program)
    monkeypatch.setattr(updates, 'fetch_new_version_for_videos', websites.fetch_videos)
    monkeypatch.setattr(updates, 'install_update_for_videos', websites.install)
    monkeypatch.setattr(updates, 'installed_version_for_videos', lambda: websites.installed)
    monkeypatch.setattr(updates, 'is_packaged', lambda: True)
    yield websites
    websites.may_install.set()


@pytest.fixture
def open_window(window, workdir, fake_moodle, qtbot):
    "@return: A function that opens the window like a new start. Videos are chosen."
    add_course(fake_moodle)

    def open_it(**options):
        write_config(workdir, fake_moodle, **{'download_linked_files': True, **options})
        main_window = window()
        main_window.resize(800, 600)
        qtbot.waitUntil(lambda: not is_looking(main_window), timeout=WAIT_MS)
        qtbot.waitUntil(main_window.download_page.start_btn.isEnabled, timeout=WAIT_MS)
        # The list is there before the worker of the scan has ended.
        qtbot.waitUntil(lambda: not main_window.download_page._workers.is_running, timeout=WAIT_MS)
        return main_window

    return open_it


def is_looking(main_window) -> bool:
    return main_window.updates._look.is_running


def has_hint(main_window) -> bool:
    return main_window.navigation._entries[main_window.act_new_update].isVisible()


def look(main_window, qtbot) -> None:
    section = main_window.settings_page.updates_section
    with qtbot.waitSignal(main_window.updates.look_finished, timeout=WAIT_MS):
        section.look_btn.click()


def settings_of(main_window):
    main_window.act_settings.trigger()
    return main_window.settings_page.updates_section


def fail_a_video(main_window, videos: int = 1) -> None:
    "The end of a run in which yt-dlp could not download videos"
    page = main_window.download_page
    page._task_model.count_failed_videos = lambda: videos
    page._on_notify_done()


def test_the_window_looks_once_a_week(open_window, websites):
    open_window()
    assert websites.asked == []

    websites.now += timedelta(days=6, hours=23)
    open_window()
    assert websites.asked == []

    websites.now += timedelta(hours=1)
    assert not has_hint(open_window())
    assert websites.asked == ['github', 'pypi']

    open_window()
    assert websites.asked == ['github', 'pypi']


def test_a_failed_look_shows_nothing_and_is_repeated_at_the_next_start(open_window, websites):
    open_window()
    websites.now += timedelta(days=7)
    websites.is_reachable = False
    main_window = open_window()
    section = settings_of(main_window)
    assert section.look_message.isHidden()
    assert 'has not looked' in section.program_card.text()

    websites.is_reachable = True
    open_window()

    assert websites.asked == ['github', 'pypi'] * 2


def test_the_switch_ends_the_look_and_the_hint(open_window, websites, workdir, qtbot):
    websites.program = PROGRAM
    main_window = open_window()
    section = settings_of(main_window)
    look(main_window, qtbot)
    assert has_hint(main_window)

    section.weekly_look.setChecked(False)
    main_window.settings_page.save_btn.click()

    assert not has_hint(main_window)
    assert section.program_card.text().startswith('Version 99.5.0 is there.')
    assert 'weekly' not in (workdir / 'config.json').read_text()
    websites.now += timedelta(days=30)
    open_window()
    assert websites.asked == ['github', 'pypi']


@pytest.mark.parametrize(
    ('program', 'videos', 'are_videos_chosen', 'expected'),
    [
        (PROGRAM, None, False, True),
        (None, NEW, True, True),
        (None, NEW, False, False),
        (None, None, True, False),
    ],
)
def test_when_the_navigation_shows_an_update(
    open_window, websites, qtbot, program, videos, are_videos_chosen, expected
):
    websites.program, websites.videos = program, videos
    main_window = open_window(download_linked_files=are_videos_chosen)

    look(main_window, qtbot)

    assert has_hint(main_window) is expected


def test_the_hint_leads_to_the_first_button_and_its_text(open_window, websites, qtbot, monkeypatch):
    websites.program = PROGRAM
    main_window = open_window()
    look(main_window, qtbot)
    opened = []
    monkeypatch.setattr(updates_section, 'open_link', opened.append)

    main_window.act_new_update.trigger()
    let_qt_finish()

    section = main_window.settings_page.updates_section
    assert main_window.focusWidget() is section.release_btn
    assert is_in_sight(section.release_btn)
    assert section.release_btn.accessibleDescription() == section.program_card.text()
    section.release_btn.click()
    assert opened == ['https://github.com/C0D3D3V/Moodle-DL/releases/tag/99.5.0']


def test_remind_me_hides_the_hint_for_four_weeks(open_window, websites, qtbot):
    websites.videos = NEW
    main_window = open_window()
    section = settings_of(main_window)
    look(main_window, qtbot)

    section.remind_btn.click()

    assert not has_hint(main_window)
    assert section.remind_btn.isHidden()
    assert main_window.focusWidget() is section.look_btn
    websites.videos = NEWER
    websites.now += timedelta(days=27)
    assert not has_hint(open_window())
    websites.now += timedelta(days=1)
    assert has_hint(open_window())


@pytest.mark.parametrize(
    ('platform', 'file_name', 'expected'),
    [
        ('win32', 'Moodle-DL-Windows-Setup.exe', 'open the file'),
        ('darwin', 'Moodle-DL-macOS.dmg', 'Replace'),
        ('linux', 'Moodle-DL-Linux-x86_64.AppImage', 'in the place of the old one'),
        ('linux', '', 'in the same way as you installed it'),
    ],
)
def test_the_card_says_how_to_update_on_this_system(
    open_window, websites, qtbot, monkeypatch, platform, file_name, expected
):
    websites.program = NewProgram('99.5.0', file_name)
    main_window = open_window()
    look(main_window, qtbot)
    monkeypatch.setattr(updates_section, 'sys', SimpleNamespace(platform=platform))

    main_window.settings_page.updates_section.show_state()

    text = main_window.settings_page.updates_section.program_card.text()
    assert expected in text
    assert file_name in text


def test_with_pip_nothing_speaks_of_an_update_for_videos(open_window, websites, qtbot, monkeypatch):
    def fail():
        raise AssertionError('yt-dlp can be there without its metadata')

    monkeypatch.setattr(updates, 'is_packaged', lambda: False)
    monkeypatch.setattr(updates, 'installed_version_for_videos', fail)
    websites.videos = NEW
    main_window = open_window()
    section = settings_of(main_window)

    look(main_window, qtbot)
    fail_a_video(main_window)

    assert websites.asked == ['github']
    assert not has_hint(main_window)
    assert section.videos_card.isHidden()
    assert section.release_btn.text() == 'What is new'
    assert main_window.download_page.update_message.isHidden()


def test_a_look_that_fails_keeps_what_is_known(open_window, websites, qtbot):
    websites.program = PROGRAM
    main_window = open_window()
    section = settings_of(main_window)
    section.look_btn.setFocus()
    look(main_window, qtbot)
    websites.is_reachable = False

    look(main_window, qtbot)

    assert 'could not look for all updates' in section.look_message.text()
    assert section.program_card.text().startswith('Version 99.5.0 is there.')
    assert main_window.focusWidget() is section.look_btn


@pytest.fixture
def slow_answer(websites, monkeypatch):
    "The websites answer when this event is set."
    may_answer = threading.Event()

    async def fetch_program():
        import asyncio

        assert await asyncio.to_thread(may_answer.wait, WAIT_MS / 1000)
        return await websites.fetch_program()

    monkeypatch.setattr(updates, 'fetch_new_program', fetch_program)
    yield may_answer
    may_answer.set()


def test_while_it_looks_the_message_has_the_focus(open_window, websites, qtbot, slow_answer):
    main_window = open_window()
    section = settings_of(main_window)
    section.look_btn.setFocus()

    for _ in range(2):
        qtbot.keyClick(main_window.focusWidget(), Qt.Key.Key_Space)

    assert main_window.focusWidget() is section.look_message
    assert section.look_message.text() == 'Looking for updates...'
    assert section.weekly_look.isChecked()
    shot(main_window, 'updates-looking')
    with qtbot.waitSignal(main_window.updates.look_finished, timeout=WAIT_MS):
        slow_answer.set()
    assert main_window.focusWidget() is section.look_btn


def test_whoever_moves_on_while_it_looks_keeps_the_focus(open_window, websites, qtbot, slow_answer):
    main_window = open_window()
    section = settings_of(main_window)
    section.look_btn.click()
    section.weekly_look.setFocus()

    with qtbot.waitSignal(main_window.updates.look_finished, timeout=WAIT_MS):
        slow_answer.set()

    assert main_window.focusWidget() is section.weekly_look


def test_whoever_comes_back_during_the_look_sees_that_it_runs(open_window, websites, qtbot, slow_answer):
    main_window = open_window()
    settings_of(main_window).look_btn.click()
    main_window.act_download.trigger()

    section = settings_of(main_window)

    assert section.look_message.isVisible()
    assert section.look_message.text() == 'Looking for updates...'
    main_window.settings_page._scroll.ensureWidgetVisible(section.look_message)
    shot(main_window, 'updates-looking-returned')
    with qtbot.waitSignal(main_window.updates.look_finished, timeout=WAIT_MS):
        slow_answer.set()
    assert section.look_message.isHidden()


def test_a_look_that_failed_in_the_meantime_is_told_once(open_window, websites, qtbot, slow_answer):
    main_window = open_window()
    websites.is_reachable = False
    settings_of(main_window).look_btn.click()
    main_window.act_download.trigger()
    with qtbot.waitSignal(main_window.updates.look_finished, timeout=WAIT_MS):
        slow_answer.set()

    section = settings_of(main_window)

    assert section.look_message.isVisible()
    assert 'could not look for all updates' in section.look_message.text()
    main_window.act_download.trigger()
    assert settings_of(main_window).look_message.isHidden()


def test_an_update_that_failed_at_the_start_is_only_offered_in_the_settings(open_window, websites, qtbot, monkeypatch):
    monkeypatch.setattr(updates, 'version_that_failed_at_the_start', lambda: NEW)
    websites.videos = NEW
    main_window = open_window()
    assert not main_window.updates.can_help_after_a_failed_video()

    look(main_window, qtbot)

    assert not has_hint(main_window)
    assert not settings_of(main_window).update_buttons.get_btn.isHidden()
    websites.videos = NEWER
    look(main_window, qtbot)
    assert has_hint(main_window)


def test_a_failed_update_is_offered_again_by_another_moodle_dl(open_window, websites, qtbot, monkeypatch):
    websites.videos = NEW
    websites.error = UpdateError(UpdateProblem.DOES_NOT_WORK, 'technical text', NEW)
    main_window = open_window()
    main_window.updates.install()
    qtbot.waitUntil(lambda: main_window.updates.step is Step.FAILED, timeout=WAIT_MS)
    assert not main_window.updates.can_help_after_a_failed_video()

    monkeypatch.setattr(updates, '__version__', '99.0.0')

    assert main_window.updates.can_help_after_a_failed_video()
    assert main_window.updates.is_hint_wanted(are_videos_chosen=True)


def test_an_installed_update_no_longer_counts_as_failed(open_window, websites, qtbot, monkeypatch):
    monkeypatch.setattr(updates, 'version_that_failed_at_the_start', lambda: NEW)
    websites.videos = NEW
    main_window = open_window()
    main_window.updates.install()
    qtbot.waitUntil(lambda: main_window.updates.step is Step.INSTALLED, timeout=WAIT_MS)

    # The included part counts again, as after an update of Moodle-DL.
    websites.installed = INCLUDED
    look(main_window, qtbot)

    assert has_hint(main_window)


def test_the_installed_update_is_not_read_for_each_question(open_window, websites, qtbot, monkeypatch):
    main_window = open_window()

    def fail():
        raise AssertionError('The whole update was read')

    with monkeypatch.context() as patch:
        patch.setattr(updates, 'installed_version_for_videos', fail)
        settings_of(main_window)
        main_window.updates.changed.emit()
        fail_a_video(main_window)

    websites.installed = NEW
    look(main_window, qtbot)
    assert main_window.updates.version_for_videos == NEW


def test_the_months_have_the_language_of_the_texts(qapp, german, monkeypatch):
    assert updates.date_of_version(NEW) == '12. Dezember 2026'
    french = QLocale('fr_FR')
    monkeypatch.setattr(QLocale, 'system', lambda: french)
    default = QLocale()
    try:
        install_translators(qapp, 'system')
        assert updates.date_of_version(NEW) == '12 December 2026'
    finally:
        QLocale.setDefault(default)


def test_the_update_runs_once_and_both_places_show_it(open_window, websites, qtbot):
    websites.videos = NEW
    main_window = open_window()
    fail_a_video(main_window, 2)
    message = main_window.download_page.update_message
    section = main_window.settings_page.updates_section
    assert message.text().startswith('2 videos could not be downloaded.')
    websites.may_install.clear()

    message.buttons.get_btn.click()
    main_window.updates.install()

    assert message.hasFocus()
    assert 'This can take a minute' in message.text()
    assert section.videos_card.text() == message.text()
    websites.may_install.set()
    qtbot.waitUntil(lambda: main_window.updates.step is Step.INSTALLED, timeout=WAIT_MS)
    assert websites.installations == 1
    assert message.buttons.restart_btn.hasFocus()
    assert main_window.download_page.scan_btn.property('kind') != 'primary'
    assert 'after a restart' in section.videos_card.text()
    assert not has_hint(main_window)


@pytest.mark.parametrize(
    ('videos', 'reason'), [(1, 'Maybe the video was deleted'), (2, 'Maybe the videos were deleted')]
)
def test_without_a_newer_update_there_is_another_reason(open_window, websites, qtbot, videos, reason):
    main_window = open_window()
    fail_a_video(main_window, videos)
    message = main_window.download_page.update_message
    message.buttons.get_btn.click()

    qtbot.waitUntil(lambda: main_window.updates.step is Step.NOTHING_NEWER, timeout=WAIT_MS)

    assert 'There is no newer update for videos.' in message.text()
    assert reason in message.text()
    assert message.buttons.first() is None
    main_window.download_page.scan_btn.click()
    assert message.isHidden()
    qtbot.waitUntil(main_window.download_page.start_btn.isEnabled, timeout=WAIT_MS)
    # Nothing newer was there on this day.
    fail_a_video(main_window)
    assert message.isHidden()


@pytest.mark.parametrize('what_happened', ['no video failed', 'the run was cancelled'])
def test_no_offer_without_a_failed_video(open_window, websites, what_happened):
    websites.videos = NEW
    main_window = open_window()
    main_window.download_page._is_cancelled = what_happened == 'the run was cancelled'

    fail_a_video(main_window, 0 if what_happened == 'no video failed' else 1)

    assert main_window.download_page.update_message.isHidden()


@pytest.mark.parametrize(
    ('problem', 'expected'),
    [
        (UpdateProblem.NOT_REACHED, 'Check your internet connection'),
        (UpdateProblem.DAMAGED, 'did not arrive complete'),
        (UpdateProblem.NOT_SAVED, 'could not be saved'),
        (UpdateProblem.DOES_NOT_WORK, 'goes on with the part for videos from 14 November 2026'),
    ],
)
def test_a_failed_update_can_be_tried_again(open_window, websites, qtbot, problem, expected):
    websites.videos = NEW
    main_window = open_window()
    section = settings_of(main_window)
    look(main_window, qtbot)
    assert has_hint(main_window)
    websites.error = UpdateError(problem, 'technical text', NEW)

    section.update_buttons.get_btn.click()
    qtbot.waitUntil(lambda: main_window.updates.step is Step.FAILED, timeout=WAIT_MS)

    assert expected in section.videos_card.text()
    assert section.update_buttons.get_btn.text() == 'Try again'
    # A version that failed its trial is only offered in the settings, until there is a newer one.
    is_offered = problem is not UpdateProblem.DOES_NOT_WORK
    assert has_hint(main_window) is is_offered
    assert main_window.updates.can_help_after_a_failed_video() is is_offered
    websites.error, websites.videos = None, NEWER
    look(main_window, qtbot)
    assert has_hint(main_window)


def test_closing_the_window_stops_the_update(open_window, websites, monkeypatch):
    has_begun, was_stopped = threading.Event(), threading.Event()

    async def hang():
        import asyncio

        has_begun.set()
        try:
            await asyncio.Event().wait()
        finally:
            was_stopped.set()

    monkeypatch.setattr(updates, 'install_update_for_videos', hang)
    main_window = open_window()
    main_window.updates.install()
    assert has_begun.wait(WAIT_MS / 1000)

    main_window.close()

    assert was_stopped.wait(WAIT_MS / 1000)


@pytest.fixture
def restarts(monkeypatch):
    "What happened in which order"
    events = []
    monkeypatch.setattr(main_window_module, 'start_moodle_dl_again', lambda: events.append('start') or True)
    return events


def test_a_restart_gives_up_the_folder_before_the_new_window_asks_for_it(open_window, websites, restarts):
    main_window = open_window()
    main_window.closing.connect(lambda: restarts.append('closing'))

    main_window.settings_page.updates_section.update_buttons.restart_btn.click()

    assert restarts[:2] == ['closing', 'start']
    assert not main_window.isVisible()


@pytest.mark.parametrize('is_restart_wanted', [False, True])
def test_a_restart_asks_while_files_are_downloaded(open_window, websites, restarts, monkeypatch, is_restart_wanted):
    main_window = open_window()
    questions = []
    monkeypatch.setattr(type(main_window.download_page), 'is_downloading', True)
    monkeypatch.setattr(
        main_window_module, 'confirm', lambda *texts, **_: questions.append(texts[1]) or is_restart_wanted
    )

    main_window.settings_page.updates_section.update_buttons.restart_btn.click()

    assert questions == ['Restart Moodle-DL?']
    assert main_window.isVisible() is not is_restart_wanted
    assert restarts == (['start'] if is_restart_wanted else [])


def test_a_restart_that_fails_leaves_the_window_open(open_window, websites, monkeypatch):
    main_window = open_window()
    told, events = [], []
    monkeypatch.setattr(main_window_module, 'start_moodle_dl_again', lambda: False)
    monkeypatch.setattr(main_window_module, 'tell', lambda *texts, **_: told.append(texts[1]))
    main_window.stays_open.connect(lambda: events.append('stays open'))

    main_window.settings_page.updates_section.update_buttons.restart_btn.click()

    assert told == ['Moodle-DL could not restart']
    assert events == ['stays open']
    assert main_window.isVisible()


def test_a_restart_from_a_folder_that_is_gone_is_no_restart(monkeypatch):
    def fail():
        raise FileNotFoundError('gone')

    monkeypatch.setattr(restart.os, 'getcwd', fail)

    assert not restart.start_moodle_dl_again()


def test_a_damaged_time_counts_as_none(open_window, websites):
    settings = open_gui_settings()
    settings.setValue('updates/first_start', '2026-01-01T00:00:00+00:00')
    settings.sync()

    open_window()

    assert websites.asked == []


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows starts no script by its first line')
def test_the_new_program_gets_the_same_folder_and_arguments_without_permissions(monkeypatch, tmp_path, qtbot):
    result = tmp_path / 'result.json'
    program = tmp_path / 'program with spaces'
    program.write_text(
        f'#!{sys.executable}\nimport json, os, sys\nfrom pathlib import Path\n'
        f'beside = Path({str(result)!r} + ".tmp")\n'
        'beside.write_text(json.dumps([sys.argv[1:], os.getcwd()]))\n'
        f'beside.rename({str(result)!r})\n'
    )
    program.chmod(0o755)
    folder = tmp_path / 'started here'
    folder.mkdir()
    monkeypatch.chdir(folder)
    monkeypatch.setattr(restart, 'path_of_program', lambda: str(program))
    monkeypatch.setattr(
        sys, 'argv', ['moodle-dl', '--gui', '--send-token-unencrypted-to', 'files.uni.example', '--path', 'my courses']
    )

    assert restart.start_moodle_dl_again()

    qtbot.waitUntil(result.exists, timeout=WAIT_MS)
    assert json.loads(result.read_text()) == [['--gui', '--path', 'my courses'], str(folder)]
    monkeypatch.setattr(restart, 'path_of_program', lambda: str(tmp_path / 'nothing'))
    assert not restart.start_moodle_dl_again()


# A program that a double click starts. Its first window presses the button, and each one writes down what it is.
RESTARTS_ONCE = """#!{python}
import json, os, sys
sys.path.append({repository!r})
{prepare}
from PySide6.QtCore import QTimer
from moodle_dl.gui import app
from moodle_dl.main import start_window_program

signs = Path({signs!r})

def write_down(name, content):
    # Beside the folder, whose entries the test counts
    unfinished = signs.with_name(f'unfinished {{os.getpid()}}')
    unfinished.write_text(json.dumps(content))
    os.replace(unfinished, signs / name)

def create_app(opts):
    created = create_app_of_moodle_dl(opts)
    if created is None:
        write_down('another window was there', None)
        return None
    _qt, window = created
    is_first = not (signs / 'first').exists()
    details = [os.getpid(), sys.argv[1:], os.getcwd(), str(window.opts.path), window.updates.version_for_videos]
    write_down('first' if is_first else 'second', details)
    restart = window.settings_page.updates_section.update_buttons.restart_btn.click
    QTimer.singleShot(0, restart if is_first else window.close)
    return created

create_app_of_moodle_dl, app.create_app = app.create_app, create_app
try:
    start_window_program()
finally:
    write_down(f'{{os.getpid()}} has ended', None)
"""


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows starts no script by its first line')
def test_after_the_restart_there_is_one_new_window_with_the_same_folder(fake_moodle, workdir, tmp_path):
    write_config(workdir, fake_moodle)
    FolderMemory().remember(workdir, is_in_use=True)
    open_gui_settings().sync()
    signs, started_in = tmp_path / 'signs', tmp_path / 'started here'
    signs.mkdir()
    started_in.mkdir()
    program = tmp_path / 'moodle-dl-of-the-test'
    repository = str(Path(moodle_dl.__file__).resolve().parent.parent)
    prepare = with_an_own_profile(tmp_path)
    program.write_text(
        RESTARTS_ONCE.format(python=sys.executable, repository=repository, prepare=prepare, signs=str(signs))
    )
    program.chmod(0o755)

    first_run = subprocess.run([str(program), '--verbose'], cwd=started_in, timeout=4 * LIMIT_SECONDS, check=False)

    try:
        wait_until(lambda: len(list(signs.iterdir())) == 4, 4 * LIMIT_SECONDS)
    finally:
        # The second window is no child of the test.
        if (signs / 'second').exists():
            process_id = json.loads((signs / 'second').read_text())[0]
            if not (signs / f'{process_id} has ended').exists():
                os.kill(process_id, signal.SIGKILL)
    first, second = (json.loads((signs / name).read_text()) for name in ('first', 'second'))
    assert first_run.returncode == 0
    assert {sign.name for sign in signs.iterdir()} == {
        'first',
        'second',
        f'{first[0]} has ended',
        f'{second[0]} has ended',
    }
    assert second[1:] == first[1:]
    assert second[1:4] == [['--verbose'], str(started_in), str(workdir)]


# As the start scripts of a package do. At the end it tells which parts of yt-dlp were loaded after the choice.
TELLS_WHAT_IS_LOADED_LATER = """
import sys
sys.path.append({repository!r})
from moodle_dl.part_for_videos import use_part_for_videos
use_part_for_videos()
loaded_before = set(sys.modules)
{prepare}
from PySide6.QtCore import QTimer
from moodle_dl import main
from moodle_dl.gui import app

def create_app(opts):
    created = create_app_of_moodle_dl(opts)
    QTimer.singleShot(0, created[1].close)
    return created

create_app_of_moodle_dl, app.create_app = app.create_app, create_app
try:
    main.{start}()
finally:
    later = [name for name in set(sys.modules) - loaded_before if name.startswith('yt_dlp')]
    Path({result!r}).write_text(f'{{sys.modules["yt_dlp"].__file__}}\\n{{later}}')
"""


@pytest.mark.parametrize('start', ['main', 'start_window_program'])
def test_a_start_loads_nothing_of_an_update_that_could_still_fail(request, fake_moodle, workdir, tmp_path, start):
    request.getfixturevalue('index').add_yt_dlp()
    install()
    add_course(fake_moodle)
    write_config(workdir, fake_moodle)
    result = tmp_path / 'result'
    repository = str(Path(moodle_dl.__file__).resolve().parent.parent)
    program = TELLS_WHAT_IS_LOADED_LATER.format(
        repository=repository, prepare=with_an_own_profile(tmp_path), start=start, result=str(result)
    )

    command = [sys.executable, '-P', '-c', program, '--path', str(workdir), '--verbose']
    finished = subprocess.run(command, capture_output=True, text=True, timeout=4 * LIMIT_SECONDS, check=False)

    assert finished.returncode == 0, finished.stdout + finished.stderr
    # A window whose worker hangs ends at once, without the result. Then the log says where the worker is.
    assert result.exists(), finished.stdout + finished.stderr
    used, later = result.read_text().splitlines()
    assert used.startswith(str(folder_of_updates()))
    assert later == '[]'


def test_an_update_that_ends_during_the_question_about_a_moved_folder_starts_nothing(
    open_window, websites, restarts, monkeypatch, fake_moodle, qtbot
):
    websites.videos = NEW
    main_window = open_window()
    page = main_window.download_page
    fail_a_video(main_window)
    websites.may_install.clear()
    page.update_message.buttons.get_btn.click()
    requests_before = len(fake_moodle.requests)

    def answer_after_the_update(*_):
        websites.may_install.set()
        qtbot.waitUntil(lambda: main_window.updates.step is Step.INSTALLED, timeout=WAIT_MS)
        assert not page._workers.is_running
        return MoveAnswer.NOT_NOW

    monkeypatch.setattr(download_page, 'ask_about_move', answer_after_the_update)

    page._on_move_unclear(SimpleNamespace(can_wait=False))

    assert restarts == []
    assert len(fake_moodle.requests) == requests_before
    assert page.update_message.buttons.restart_btn.isVisible()


@pytest.mark.usefixtures('german')
@pytest.mark.parametrize('font', ['normal', 'large'])
def test_all_states_fit_in_a_small_window(open_window, websites, qtbot, request, font):
    if font == 'large':
        request.getfixturevalue('large_font')
    websites.program, websites.videos = PROGRAM, NEW
    main_window = open_window()
    page, section = main_window.download_page, main_window.settings_page.updates_section

    def check(name: str) -> None:
        let_qt_finish()
        assert not pages_that_scroll_sideways(main_window)
        assert not cut_off_texts(main_window)
        assert not problems_of(main_window)
        shot(main_window, f'updates-{name}')

    fail_a_video(main_window)
    check('offer')
    look(main_window, qtbot)
    main_window.act_new_update.trigger()
    check('new')
    section.remind_btn.click()
    check('remind-me')
    websites.error = UpdateError(UpdateProblem.DOES_NOT_WORK, 'text', NEW)
    for name, step in (('failed', Step.FAILED), ('installed', Step.INSTALLED)):
        section.update_buttons.get_btn.click()
        check(f'running-until-{name}')
        qtbot.waitUntil(lambda step=step: main_window.updates.step is step, timeout=WAIT_MS)
        check(name)
        websites.error = None
    main_window.act_download.trigger()
    assert page.update_message.isVisible()
    check('installed-download')
