"""The window of a double click: it asks once for its folder, finds it again, and can switch to another one."""

import errno
import json
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip('PySide6')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QLabel, QPushButton, QWidget  # noqa: E402

from moodle_dl.core import folder_choice  # noqa: E402
from moodle_dl.core.folder_choice import FolderState  # noqa: E402
from moodle_dl.gui import desktop_window  # noqa: E402
from moodle_dl.gui.desktop_window import DesktopWindow  # noqa: E402
from moodle_dl.gui.folder_memory import FolderMemory  # noqa: E402
from moodle_dl.gui.main_window import MainWindow  # noqa: E402
from moodle_dl.gui.one_window import SECONDS_TO_ANSWER, Window, WindowOfAFolder  # noqa: E402
from moodle_dl.gui.pages import folder_page  # noqa: E402
from moodle_dl.gui.pages.download_page import Phase  # noqa: E402
from moodle_dl.gui.widgets.adaptive import TextLabel  # noqa: E402
from moodle_dl.gui.workers import AsyncWorker  # noqa: E402
from moodle_dl.main import get_parser, post_process_opts  # noqa: E402
from moodle_dl.types import MoodleDlOpts  # noqa: E402
from tests.conftest import write_config  # noqa: E402
from tests.gui.helpers import (  # noqa: E402
    PDF,
    WAIT_MS,
    add_course,
    enter_password,
    let_qt_finish,
    open_ways,
    shot,
    wait_for_the_end_of_the_download,
)
from tests.gui.layout_checks import cut_off_texts, is_in_sight, pages_that_scroll_sideways  # noqa: E402
from tests.gui.test_accessibility import problems_of, tab_order  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture(autouse=True)
def home(tmp_path, isolated_qt_settings) -> Path:
    path = tmp_path / 'home'
    path.mkdir()
    return path


def options_without_a_folder() -> MoodleDlOpts:
    parser = get_parser()
    parser.set_defaults(path=None)
    return post_process_opts(MoodleDlOpts(**vars(parser.parse_args(['--gui']))))


@pytest.fixture
def start(qtbot, language_of_the_test, root_log_level):
    "Each call is one double click."

    def start_window(**options) -> DesktopWindow:
        memory, place = FolderMemory(), WindowOfAFolder()
        last = memory.last()
        assert place.take(Path(last.path) if last else None) is Window.THIS_ONE
        window = DesktopWindow(replace(options_without_a_folder(), **options), memory, place)
        window.closing.connect(place.leave)
        qtbot.addWidget(window)
        window.resize(800, 600)
        window.show()
        return window

    return start_window


@pytest.fixture
def choose_in_the_system_window(monkeypatch):
    "The next folder that the window of the system returns. Empty if the student cancels there."

    def choose(folder: Path | str) -> None:
        monkeypatch.setattr(folder_page.QFileDialog, 'getExistingDirectory', lambda *_: str(folder))

    return choose


def used_folder(path: Path, site, **options) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    write_config(path, site, **options)
    return path


def page_of(window: DesktopWindow) -> QWidget:
    return window._views.currentWidget()


def is_program_open(window: DesktopWindow) -> bool:
    return page_of(window) is window._view_of_folder


def shown_texts(top: QWidget) -> str:
    return '\n'.join(label.text() for label in top.findChildren(QLabel) if label.isVisibleTo(top))


def files_in(folder: Path) -> list[Path]:
    return sorted(folder.rglob('*'))


# --- The first start ---


def test_first_start_creates_nothing_before_continue(start, home):
    window = start()
    page = page_of(window)

    assert page.card.path.text() == str(home / 'Moodle-DL')
    assert window.focusWidget() is page.continue_btn
    shot(window, 'folder-first-start')
    window.close()

    assert files_in(home) == []
    assert FolderMemory().last() is None


def test_continue_creates_the_folder_and_leads_to_the_login(start, home, qtbot):
    window = start()

    qtbot.keyClick(page_of(window).continue_btn, Qt.Key.Key_Space)

    assert is_program_open(window)
    assert window.stack.currentIndex() == MainWindow.PAGE_LOGIN
    assert str(home / 'Moodle-DL') in shown_texts(window.login_page)
    shot(window, 'login-with-folder')
    assert files_in(home) == [home / 'Moodle-DL']
    window.close()
    # The folder is still empty, and that is normal without a login.
    assert is_program_open(start())


def test_login_is_saved_in_the_chosen_folder(start, qtbot, fake_moodle, home, choose_in_the_system_window):
    add_course(fake_moodle)
    (home / 'Uni').mkdir()
    choose_in_the_system_window(home / 'Uni')
    window = start()
    page_of(window).other_btn.click()
    page_of(window).continue_btn.click()
    login = window.login_page

    open_ways(login, qtbot, fake_moodle.base_url)
    enter_password(login, fake_moodle.username, fake_moodle.password)

    qtbot.waitUntil(lambda: window.stack.currentIndex() == MainWindow.PAGE_CONFIG, timeout=WAIT_MS)
    assert 'token' in json.loads((home / 'Uni' / 'config.json').read_text(encoding='utf-8'))
    assert FolderMemory().last().was_in_use


def test_files_of_a_terminal_user_go_on_with_their_language(
    start, qtbot, fake_moodle, home, choose_in_the_system_window
):
    add_course(fake_moodle)
    archive = used_folder(home / 'Moodle', fake_moodle, language='de')
    choose_in_the_system_window(archive)
    window = start()

    page_of(window).other_btn.click()
    assert 'It goes on with them' in page_of(window).card.sentence.text()
    page_of(window).continue_btn.click()

    page = window.download_page
    qtbot.waitUntil(lambda: page.start_btn.isEnabled() and not page._workers.is_running, timeout=WAIT_MS)
    assert page.start_btn.text() == 'Download starten'
    page.start_btn.click()
    wait_for_the_end_of_the_download(qtbot, page)
    assert (archive / 'Databases' / 'Intro' / 'intro.pdf').read_bytes() == PDF


def test_cancel_in_the_system_window_changes_nothing(start, home, choose_in_the_system_window):
    choose_in_the_system_window('')
    window = start()

    page_of(window).other_btn.click()

    assert page_of(window).card.path.text() == str(home / 'Moodle-DL')


def test_folder_of_a_cloud_brings_a_warning_that_does_not_stop(start, home, choose_in_the_system_window):
    folder = home / 'Nextcloud' / 'Uni'
    folder.mkdir(parents=True)
    choose_in_the_system_window(folder)
    window = start()
    page = page_of(window)

    page.other_btn.click()
    let_qt_finish()

    assert 'synced with Nextcloud' in page.message.text()
    assert page.message.level == 'warning'
    assert page.continue_btn.isEnabled()
    assert window.focusWidget() is page.continue_btn
    shot(window, 'folder-cloud')


def test_folder_that_can_not_be_created_is_not_remembered(start, home, choose_in_the_system_window):
    window = start()
    page = page_of(window)
    # Something takes the place after the page has looked.
    (home / 'Moodle-DL').touch()

    page.continue_btn.click()

    assert 'may not save anything' in page.message.text()
    assert window.focusWidget() is page.other_btn
    assert FolderMemory().last() is None
    shot(window, 'folder-refused')
    choose_in_the_system_window(home)
    page.other_btn.click()
    assert not page.message.isVisible()


def test_full_disk_is_named(start, monkeypatch):
    def fail(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, 'No space left on device')

    monkeypatch.setattr(folder_choice, 'open', fail, raising=False)
    window = start()

    page_of(window).continue_btn.click()

    assert 'no space left' in page_of(window).message.text()
    assert FolderMemory().last() is None


# --- Every later start ---


@pytest.fixture
def last_folder(fake_moodle, home) -> Path:
    folder = used_folder(home / 'Moodle-DL', fake_moodle)
    FolderMemory().remember(folder, is_in_use=True)
    return folder


def test_second_start_asks_nothing(start, last_folder):
    window = start()

    assert is_program_open(window)
    assert window.stack.currentIndex() == MainWindow.PAGE_DOWNLOAD


@pytest.mark.parametrize('is_mount_point_left', [False, True])
def test_folder_on_a_drive_that_comes_back(start, last_folder, home, is_mount_point_left):
    last_folder.rename(home / 'unplugged')
    if is_mount_point_left:
        last_folder.mkdir()
    window = start()
    page = page_of(window)
    assert page.headline.text() == 'Your folder is not there'
    assert window.focusWidget() is page.try_again_btn
    shot(window, 'folder-gone')

    page.try_again_btn.click()

    assert page.message.text() == 'The folder is still not there.'
    assert window.focusWidget() is page.try_again_btn
    assert last_folder.exists() == is_mount_point_left
    if is_mount_point_left:
        last_folder.rmdir()
    (home / 'unplugged').rename(last_folder)

    page.try_again_btn.click()

    assert is_program_open(window)


def test_write_protected_folder_is_explained(start, last_folder, monkeypatch):
    monkeypatch.setattr(desktop_window, 'look_at_last_folder', lambda *_: FolderState.WRITE_PROTECTED)
    window = start()

    assert 'may not write' in page_of(window).headline.text()
    page_of(window).try_again_btn.click()
    assert 'still can not write' in page_of(window).message.text()
    shot(window, 'folder-write-protected')


def test_beginning_anew_needs_a_clear_answer(start, last_folder, home, choose_in_the_system_window):
    last_folder.rename(home / 'unplugged')
    (home / 'New').mkdir()
    choose_in_the_system_window(home / 'New')
    window = start()

    page_of(window).other_btn.click()

    page = page_of(window)
    assert 'nothing of Moodle-DL in this folder' in page.message.text()
    assert page.continue_btn.text() == 'Begin anew'
    shot(window, 'folder-begin-anew')
    page.back_btn.click()
    assert page_of(window).headline.text() == 'Your folder is not there'
    assert FolderMemory().last().path == str(last_folder)

    choose_in_the_system_window(home / 'unplugged')
    page_of(window).other_btn.click()
    assert page_of(window).continue_btn.text() == 'Continue'
    page_of(window).continue_btn.click()
    assert is_program_open(window)
    assert FolderMemory().last().path == str(home / 'unplugged')


@pytest.mark.parametrize('is_empty', [False, True])
def test_lost_folder_can_be_chosen_by_hand(
    start, last_folder, home, choose_in_the_system_window, monkeypatch, is_empty
):
    monkeypatch.setattr(desktop_window, 'tell', lambda _parent, title, _text: pytest.fail(title))
    last_folder.rename(home / 'unplugged')
    window = start()
    if is_empty:
        last_folder.mkdir()
    else:
        (home / 'unplugged').rename(last_folder)
    choose_in_the_system_window(last_folder)

    page_of(window).other_btn.click()
    page_of(window).continue_btn.click()

    assert is_program_open(window)
    assert window.opts.path == str(last_folder)


# --- Another folder ---


def test_switching_shows_nothing_of_the_first_folder(
    start, qtbot, fake_moodle, last_folder, home, choose_in_the_system_window
):
    add_course(fake_moodle)
    window = start()
    qtbot.waitUntil(lambda: window.download_page.start_btn.isEnabled(), timeout=WAIT_MS)
    window.act_settings.trigger()
    shot(window, 'settings-with-folder')
    (home / 'Second account').mkdir()
    choose_in_the_system_window(home / 'Second account')

    window.settings_page.switch_folder_btn.click()
    page = page_of(window)
    assert not page.continue_btn.isEnabled()
    shot(window, 'switch-folder')
    page.other_btn.click()
    page.continue_btn.click()
    let_qt_finish()

    assert window.stack.currentIndex() == MainWindow.PAGE_LOGIN
    assert not window.act_download.isEnabled()
    assert window.download_page._preview_model.rowCount() == 0
    assert window.login_page.address_step.url_input.text() == ''
    assert not window.config.is_present()
    assert not any(str(last_folder) in label.text() for label in window.findChildren(QLabel))
    assert FolderMemory().last().path == str(home / 'Second account')


def test_a_flag_for_a_server_without_encryption_counts_only_for_the_first_folder(
    start, last_folder, home, choose_in_the_system_window
):
    window = start(send_token_unencrypted_to=['files.uni.example'])
    servers_in_the_first = window.opts.send_token_unencrypted_to

    (home / 'second').mkdir()
    choose_in_the_system_window(home / 'second')

    window.settings_page.switch_folder_btn.click()
    page_of(window).other_btn.click()
    page_of(window).continue_btn.click()

    assert window.opts.path == str(home / 'second')
    assert servers_in_the_first == ['files.uni.example']
    assert window.opts.send_token_unencrypted_to == []


def test_way_back_to_a_used_folder(start, qtbot, fake_moodle, last_folder, home):
    add_course(fake_moodle)
    second = used_folder(home / 'Second', fake_moodle)
    FolderMemory().remember(second, is_in_use=True)
    gone = home / 'Gone'
    FolderMemory().remember(gone, is_in_use=True)
    FolderMemory().remember(second, is_in_use=True)
    window = start()
    window.act_settings.trigger()
    window.settings_page.switch_folder_btn.click()
    page = page_of(window)

    assert [used.toolTip() for used in page.used_folder_btns] == [str(last_folder)]
    assert window.focusWidget() is page.used_folder_btns[0]
    page.used_folder_btns[0].click()
    page.continue_btn.click()

    assert window.opts.path == str(last_folder)
    # Each key works once, although the pages were built twice.
    window.act_settings.trigger()
    assert window.stack.currentIndex() == MainWindow.PAGE_SETTINGS
    assert len(window.actions()) == len({action.objectName() for action in window.actions()})


def test_escape_leads_back_to_the_settings(start, qtbot, last_folder):
    window = start()
    window.act_settings.trigger()
    window.settings_page.switch_folder_btn.setFocus()
    window.settings_page.switch_folder_btn.click()
    assert not window.act_download.isEnabled()

    # A key of a button works only in the active window.
    with qtbot.waitActive(window):
        window.activateWindow()
    qtbot.keyClick(window.focusWidget(), Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: is_program_open(window), timeout=WAIT_MS)

    assert is_program_open(window)
    assert window.stack.currentIndex() == MainWindow.PAGE_SETTINGS
    assert window.focusWidget() is window.settings_page.switch_folder_btn
    assert window.act_download.isEnabled()


def test_login_that_ends_behind_the_page_wakes_no_key(start, qtbot, fake_moodle, home):
    window = start()
    page_of(window).continue_btn.click()
    window.login_page.switch_folder_btn.click()
    write_config(home / 'Moodle-DL', fake_moodle)

    window.login_page.login_successful.emit()

    assert not any(action.isEnabled() for action in window.actions())
    page_of(window).back_btn.click()
    assert all(action.isEnabled() for action in window.actions())
    assert window.stack.currentIndex() == MainWindow.PAGE_CONFIG
    assert window.focusWidget().isVisible()
    assert window.focusWidget().objectName() == 'go_to_courses'


def test_back_gives_the_focus_to_the_button_also_if_nothing_had_it(start, last_folder):
    window = start()
    window.act_settings.trigger()
    if window.focusWidget() is not None:
        window.focusWidget().clearFocus()
    window.settings_page.switch_folder_btn.click()

    page_of(window).back_btn.click()

    assert window.focusWidget() is window.settings_page.switch_folder_btn


def test_folder_without_settings_has_the_language_of_the_system(start, last_folder, fake_moodle, home, monkeypatch):
    write_config(last_folder, fake_moodle, language='de')
    languages = []
    monkeypatch.setattr(desktop_window, 'install_translators', lambda _app, language: languages.append(language))
    window = start()
    window.settings_page.switch_folder_btn.click()

    page_of(window).folder_wanted.emit(home / 'New')

    assert languages == ['de', 'system']


def test_log_names_the_ffmpeg_of_the_folder(start, last_folder, fake_moodle, caplog):
    write_config(last_folder, fake_moodle, verbose=True, yt_dlp_options={'ffmpeg_location': '/opt/own/ffmpeg'})

    start()

    assert 'ffmpeg: /opt/own/ffmpeg (from yt_dlp_options)' in caplog.text


@pytest.mark.parametrize('is_confirmed', [False, True])
def test_running_download_asks_first(start, monkeypatch, last_folder, home, choose_in_the_system_window, is_confirmed):
    questions = []

    def answer(_parent, title, *_args, **_kwargs):
        questions.append(title)
        return is_confirmed

    monkeypatch.setattr(desktop_window, 'confirm', answer)
    (home / 'New').mkdir()
    choose_in_the_system_window(home / 'New')
    window = start()
    window.settings_page.switch_folder_btn.click()
    window.download_page._phase = Phase.DOWNLOADING
    page_of(window).other_btn.click()

    page_of(window).continue_btn.click()

    assert questions == ['Switch the folder?']
    assert is_program_open(window) == is_confirmed
    assert window.opts.path == str(home / 'New' if is_confirmed else last_folder)


def test_switching_ends_a_running_download_and_the_way_back_finds_its_file(
    start, qtbot, monkeypatch, fake_moodle, stalled_files, last_folder, home, choose_in_the_system_window
):
    monkeypatch.setattr(desktop_window, 'confirm', lambda *_, **__: True)
    add_course(fake_moodle)
    second = used_folder(home / 'Second', fake_moodle)
    choose_in_the_system_window(second)
    stalled_files.add('intro.pdf')
    window = start()
    first_page = window.download_page
    qtbot.waitUntil(first_page.start_btn.isEnabled, timeout=WAIT_MS)
    first_page.start_btn.click()
    qtbot.waitUntil(lambda: first_page.is_downloading and first_page.progress_bar.isVisible(), timeout=WAIT_MS)
    download = first_page._download_worker

    window.settings_page.switch_folder_btn.click()
    page_of(window).other_btn.click()
    page_of(window).continue_btn.click()

    qtbot.waitUntil(lambda: window.download_page.start_btn.isEnabled(), timeout=WAIT_MS)
    # It has ended and is deleted, so nothing of the first folder stays in the program.
    qtbot.waitUntil(lambda: download not in AsyncWorker._running, timeout=WAIT_MS)
    assert not (second / 'Databases').exists()
    stalled_files.clear()
    window.settings_page.switch_folder_btn.click()
    page_of(window).used_folder_btns[0].click()
    page_of(window).continue_btn.click()
    page = window.download_page
    qtbot.waitUntil(lambda: page.start_btn.isEnabled() and not page._workers.is_running, timeout=WAIT_MS)
    page.start_btn.click()
    wait_for_the_end_of_the_download(qtbot, page)
    assert (last_folder / 'Databases' / 'Intro' / 'intro.pdf').read_bytes() == PDF


@pytest.mark.parametrize('whose_window', [Window.ANOTHER_ONE, Window.DOES_NOT_ANSWER])
def test_folder_of_another_window_stays_there(
    start, monkeypatch, last_folder, home, choose_in_the_system_window, whose_window
):
    warnings = []
    monkeypatch.setattr(desktop_window, 'tell', lambda _parent, title, _text: warnings.append(title))
    (home / 'New').mkdir()
    choose_in_the_system_window(home / 'New')
    window = start()
    window.settings_page.switch_folder_btn.click()
    page_of(window).other_btn.click()
    seconds_to_wait = []

    def take(_place, _folder, seconds_to_start):
        seconds_to_wait.append(seconds_to_start)
        return whose_window

    monkeypatch.setattr(WindowOfAFolder, 'take', take)

    page_of(window).continue_btn.click()

    # An open window does not react while it waits.
    assert seconds_to_wait == [SECONDS_TO_ANSWER]
    assert not is_program_open(window)
    assert FolderMemory().last().path == str(last_folder)
    if whose_window is Window.ANOTHER_ONE:
        assert 'already open in another window' in page_of(window).message.text()
    else:
        assert warnings == ['Moodle-DL is already open, but does not answer']


def test_window_of_the_terminal_offers_no_other_folder(window, workdir, fake_moodle):
    write_config(workdir, fake_moodle)

    main_window = window()

    assert main_window.findChild(QWidget, 'switch_folder') is None
    assert FolderMemory().last() is None


def test_damaged_memory_asks_again(start, home):
    from moodle_dl.gui.gui_settings import open_gui_settings

    for value in ('{broken', '[1]', '{"path": "x"}', '[{"path": "x"}]'):
        open_gui_settings().setValue('folders', value)

        window = start()

        assert page_of(window).card.path.text() == str(home / 'Moodle-DL')
        window.close()


def test_only_the_last_folders_are_offered(home):
    memory = FolderMemory()
    for number in range(8):
        (home / str(number)).mkdir()
        memory.remember(home / str(number), is_in_use=True)

    assert [path.name for path in memory.others_to_switch_to(home / '7')] == ['6', '5', '4', '3', '2']


# --- Everybody can use it ---

LONG_NAME = 'Einfuehrung_in_die_Programmierung_und_Softwaretechnik_Wintersemester'


def folder_pages(window, home, choose_in_the_system_window):
    "Yields each state of the pages, and its message if it has one."
    page = page_of(window)
    yield page, None
    long_folder = home / 'Dropbox' / LONG_NAME
    long_folder.mkdir(parents=True)
    (long_folder / 'thesis.txt').touch()
    choose_in_the_system_window(long_folder)
    page.other_btn.click()
    yield page, page.message
    (long_folder / 'Moodle-DL').touch()
    page.continue_btn.click()
    yield page, page.message
    (long_folder / 'Moodle-DL').unlink()
    page.continue_btn.click()
    yield window.login_page, None
    used = home / 'Used' / LONG_NAME / LONG_NAME
    used.mkdir(parents=True)
    FolderMemory().remember(used, is_in_use=True)
    FolderMemory().remember(long_folder / 'Moodle-DL', is_in_use=True)
    window.login_page.switch_folder_btn.click()
    yield page_of(window), None
    choose_in_the_system_window(home / LONG_NAME)
    page_of(window).other_btn.click()
    yield page_of(window), None


def outside_of(window: DesktopWindow, page: QWidget) -> list[str]:
    "The buttons that end beside the window"
    return [
        push_button.objectName()
        for push_button in page.findChildren(QPushButton)
        if push_button.isVisible() and push_button.mapTo(window, push_button.rect().topRight()).x() >= window.width()
    ]


@pytest.mark.parametrize('font', ['normal', 'large'])
def test_german_pages_fit_into_a_small_window(start, german, home, choose_in_the_system_window, request, font):
    if font == 'large':
        request.getfixturevalue('large_font')
    window = start()

    for number, (page, message) in enumerate(folder_pages(window, home, choose_in_the_system_window)):
        let_qt_finish()
        shot(window, f'folder-german-{number}')
        assert cut_off_texts(page) == []
        assert pages_that_scroll_sideways(page) == []
        assert problems_of(page) == []
        assert outside_of(window, page) == []
        if message is not None:
            assert is_in_sight(message)
            assert not window.focusWidget().visibleRegion().isEmpty()


@pytest.mark.parametrize('font', ['normal', 'large'])
def test_german_page_of_a_lost_folder_fits(start, german, last_folder, home, request, font):
    if font == 'large':
        request.getfixturevalue('large_font')
    last_folder.rename(home / 'unplugged')
    window = start()
    page = page_of(window)

    page.try_again_btn.click()
    let_qt_finish()

    shot(window, 'folder-german-gone')
    assert cut_off_texts(page) == []
    assert pages_that_scroll_sideways(page) == []
    assert problems_of(page) == []


def test_screen_reader_hears_what_happens_with_the_folder(start, home):
    window = start()
    page = page_of(window)

    assert page.card.accessibleName() == f'Folder: {home / "Moodle-DL"}. This folder will be created.'
    assert page.continue_btn.accessibleDescription() == f'{home / "Moodle-DL"}. This folder will be created.'
    assert 'Where should your course files go?' in page._spoken_text()


def test_warning_is_read_once_together_with_its_folder(start, home, choose_in_the_system_window, monkeypatch):
    spoken = []
    for module in ('pages.folder_page', 'widgets.message'):
        monkeypatch.setattr(f'moodle_dl.gui.{module}.announce', lambda _widget, text: spoken.append(text))
    (home / 'Nextcloud').mkdir()
    choose_in_the_system_window(home / 'Nextcloud')
    window = start()
    let_qt_finish()
    spoken.clear()

    page_of(window).other_btn.click()

    assert len(spoken) == 1
    assert 'This folder is empty.' in spoken[0]
    assert 'synced with Nextcloud' in spoken[0]


def test_tab_order(start, qtbot):
    window = start()

    assert tab_order(window, page_of(window).other_btn, qtbot) == ['other_folder', 'continue']


def test_long_path_of_a_used_folder_keeps_its_end(start, fake_moodle, last_folder, home):
    long_folder = used_folder(home / LONG_NAME / 'R&D', fake_moodle)
    FolderMemory().remember(long_folder, is_in_use=True)
    FolderMemory().remember(last_folder, is_in_use=True)
    window = start()
    window.settings_page.switch_folder_btn.click()
    let_qt_finish()
    used = page_of(window).used_folder_btns[0]
    used.resize(used.sizeHint())
    assert used._shortened_text() == used.text()
    used.resize(used.fontMetrics().averageCharWidth() * 40, used.height())

    assert used.accessibleName() == used.toolTip() == str(long_folder)
    assert used._shortened_text().endswith('R&&D')
    assert '\N{HORIZONTAL ELLIPSIS}' in used._shortened_text()
    assert not isinstance(used, TextLabel)
